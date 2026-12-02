"""Persistent watchlist, market calendar and alert state machine."""
import math
import secrets
from contextlib import contextmanager
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
import exchange_calendars as xc
import pandas as pd
import requests

UTC = timezone.utc
CALENDARS = {'XPAR': 'Paris', 'XAMS': 'Amsterdam', 'XBRU': 'Bruxelles', 'XFRA': 'Francfort', 'XLON': 'Londres', 'XMIL': 'Milan'}


def utcnow():
    return datetime.now(UTC)


def calendar(name, now):
    return xc.get_calendar(name, start=f'{now.year-1}-01-01', end=f'{now.year+1}-12-31')


def session_bounds(name, now):
    cal = calendar(name, now)
    day = pd.Timestamp(now.astimezone(cal.tz).date())
    if not cal.is_session(day):
        return None
    return cal.session_open(day).to_pydatetime(), cal.session_close(day).to_pydatetime()


def market_open(name, now):
    bounds = session_bounds(name, now)
    return bool(bounds and bounds[0] <= now < bounds[1])


def validate(symbol, low, high, market):
    symbol = symbol.strip().upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9.^=-]{0,24}', symbol):
        raise ValueError('Ticker invalide (exemple : STMPA.PA).')
    try:
        low, high = float(str(low).replace(',', '.')), float(str(high).replace(',', '.'))
    except (ValueError, TypeError):
        raise ValueError('Les deux seuils doivent être des nombres.') from None
    if not all(math.isfinite(x) and x > 0 for x in (low, high)) or low >= high:
        raise ValueError('Les seuils doivent être positifs, avec le seuil bas inférieur au seuil haut.')
    if market not in CALENDARS:
        raise ValueError('Marché inconnu.')
    return symbol, low, high, market


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self.lock = threading.RLock()
        with self.db() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS watches (
              symbol TEXT PRIMARY KEY, low REAL NOT NULL, high REAL NOT NULL,
              market TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
              zone TEXT NOT NULL DEFAULT 'inside', price REAL, currency TEXT,
              quote_at TEXT, close REAL, close_date TEXT, checked_at TEXT,
              error TEXT, last_alert TEXT);
            CREATE TABLE IF NOT EXISTS events (
              id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, symbol TEXT, message TEXT);
            ''')

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=20)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def rows(self):
        with self.lock, self.db() as c:
            return [dict(r) for r in c.execute('SELECT * FROM watches ORDER BY symbol')]

    def events(self):
        with self.lock, self.db() as c:
            return [dict(r) for r in c.execute('SELECT * FROM events ORDER BY id DESC LIMIT 20')]

    def save(self, symbol, low, high, market):
        values = validate(symbol, low, high, market)
        with self.lock, self.db() as c:
            old = c.execute('SELECT * FROM watches WHERE symbol=?', (values[0],)).fetchone()
            if old and (old['low'], old['high'], old['market']) == values[1:]:
                return
            c.execute('''INSERT INTO watches(symbol,low,high,market,revision) VALUES(?,?,?,?,?)
              ON CONFLICT(symbol) DO UPDATE SET low=excluded.low, high=excluded.high,
              market=excluded.market, revision=excluded.revision, zone='inside', error=NULL''', (*values,secrets.randbits(62)))

    def delete(self, symbol):
        with self.lock, self.db() as c:
            c.execute('DELETE FROM watches WHERE symbol=?', (symbol,))


def get_json(url, **kwargs):
    # Never include request URLs in errors: Telegram URLs contain a secret.
    try:
        r = requests.get(url, timeout=(5, 15), headers={'User-Agent': 'Mozilla/5.0'}, **kwargs)
        r.raise_for_status()
        return r.json()
    except requests.RequestException:
        raise RuntimeError('Source de cours indisponible (réseau ou limite fournisseur).') from None


def fetch_quote(symbol, market, now):
    from urllib.parse import quote
    url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + quote(symbol, safe='')
    payload = get_json(url, params={'range': '1mo', 'interval': '1d'})
    result = payload.get('chart', {}).get('result')
    if not result:
        raise RuntimeError('Ticker introuvable ou données Yahoo indisponibles.')
    result = result[0]
    meta = result['meta']
    if meta.get('symbol', '').upper() != symbol:
        raise RuntimeError('La source a retourné un autre instrument.')
    price = float(meta['regularMarketPrice'])
    when = datetime.fromtimestamp(meta['regularMarketTime'], UTC)
    if not math.isfinite(price) or price <= 0:
        raise RuntimeError('Cours invalide.')
    currency = meta.get('currency')
    if not currency:
        raise RuntimeError('Devise absente de la source.')
    cal = calendar(market, now)
    closes = result['indicators']['quote'][0]['close']
    completed = []
    for stamp, value in zip(result.get('timestamp', []), closes):
        day = pd.Timestamp(datetime.fromtimestamp(stamp, UTC).astimezone(cal.tz).date())
        if value is not None and math.isfinite(value) and value > 0 and cal.is_session(day):
            # Allow the provider to publish the final daily candle after the auction.
            if cal.session_close(day).to_pydatetime() + timedelta(minutes=20) <= now:
                completed.append((str(day.date()), float(value)))
    close_date, close = completed[-1] if completed else (None, None)
    return dict(price=price, currency=currency, quote_at=when.isoformat(), close=close, close_date=close_date)


class Telegram:
    def __init__(self, token, chat_id):
        self.token, self.chat_id = token, chat_id

    @property
    def configured(self):
        return bool(self.token and self.chat_id)

    def send(self, message):
        if not self.configured:
            raise RuntimeError('Telegram non configuré : renseigner le fichier .env.')
        try:
            response = requests.post(f'https://api.telegram.org/bot{self.token}/sendMessage',
                                     json={'chat_id': self.chat_id, 'text': message}, timeout=(5, 10))
            response.raise_for_status()
            if not response.json().get('ok'):
                raise ValueError('not ok')
        except (requests.RequestException, ValueError):
            raise RuntimeError('Échec Telegram : vérifier token, chat ID et accès réseau. Nouvelle tentative au prochain contrôle.') from None


class Monitor:
    def __init__(self, store, telegram, fetch=fetch_quote, max_age=25):
        self.store, self.telegram, self.fetch, self.max_age = store, telegram, fetch, max_age
        self.run_lock = threading.Lock()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.last_cycle = None
        self.worker_error = None

    def check(self, now=None, refresh_all=False):
        now = now or utcnow()
        if not self.run_lock.acquire(blocking=False):
            return
        try:
            for row in self.store.rows():
                try:
                    bounds = session_bounds(row['market'], now)
                    opened = bool(bounds and bounds[0] <= now < bounds[1])
                    closing_refresh = bool(bounds and bounds[1]+timedelta(minutes=20) <= now < bounds[1]+timedelta(minutes=45))
                    if not (opened or refresh_all or closing_refresh):
                        continue
                    q = self.fetch(row['symbol'], row['market'], now)
                    self.apply(row, q, now, opened)
                except Exception as exc:
                    # No traceback / request objects: tokens must never appear in logs.
                    message = str(exc) if isinstance(exc, RuntimeError) else 'Données invalides ou erreur de calendrier.'
                    with self.store.lock, self.store.db() as c:
                        c.execute('UPDATE watches SET error=?, checked_at=? WHERE symbol=? AND revision=?',
                                  (message, now.isoformat(), row['symbol'], row['revision']))
            self.last_cycle = now.isoformat()
        finally:
            self.run_lock.release()

    def apply(self, snapshot, q, now, opened):
        with self.store.lock, self.store.db() as c:
            r = c.execute('SELECT * FROM watches WHERE symbol=?', (snapshot['symbol'],)).fetchone()
            if not r or r['revision'] != snapshot['revision']:
                return  # Deleted/edited during the quote request: discard the old evaluation.
            when = datetime.fromisoformat(q['quote_at'])
            age = (now-when).total_seconds()
            bounds = session_bounds(r['market'], now)
            fresh = opened and bounds[0] <= when <= now and age <= self.max_age*60
            error = None if not opened or fresh else 'Cours ancien ou hors séance : aucune alerte.'
            c.execute('''UPDATE watches SET price=?,currency=?,quote_at=?,close=?,close_date=?,checked_at=?,error=?
                         WHERE symbol=?''', (q['price'],q['currency'],q['quote_at'],q['close'],q['close_date'],now.isoformat(),error,r['symbol']))
            if not fresh:
                return
            zone = 'low' if q['price'] < r['low'] else 'high' if q['price'] > r['high'] else 'inside'
            if zone == r['zone']:
                return
            if zone != 'inside':
                direction = 'BAS — achat à étudier' if zone == 'low' else 'HAUT — vente à étudier'
                threshold = r['low'] if zone == 'low' else r['high']
                message = (f"🔔 {r['symbol']} : seuil {direction}\nCours : {q['price']:.4f} {q['currency']}\n"
                           f"Seuil : {threshold:g} {q['currency']}\nCotation : {q['quote_at']}\n"
                           'Source Yahoo, cours potentiellement différé. Alerte manuelle, aucun ordre envoyé.')
                try:
                    self.telegram.send(message)
                except RuntimeError as exc:
                    c.execute('UPDATE watches SET error=? WHERE symbol=?', (str(exc),r['symbol']))
                    return  # Keep old zone so the next valid observation retries.
                c.execute('INSERT INTO events(at,symbol,message) VALUES(?,?,?)', (now.isoformat(),r['symbol'],message))
                c.execute('DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)')
                c.execute('UPDATE watches SET last_alert=? WHERE symbol=?',(now.isoformat(),r['symbol']))
            c.execute('UPDATE watches SET zone=? WHERE symbol=?',(zone,r['symbol']))

    def loop(self):
        first = True
        while not self.stop.is_set():
            try:
                self.check(refresh_all=first)
                self.worker_error = None
            except Exception:
                self.worker_error = 'Erreur interne du moniteur ; nouvelle tentative au prochain cycle.'
            first = False
            # Align to :00/:10/... rather than adding network duration to the interval.
            now = utcnow().timestamp()
            first = self.wake.wait(max(1, 600 - now % 600))
            self.wake.clear()
