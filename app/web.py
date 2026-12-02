import hmac
import os
import secrets
import threading
from datetime import datetime
from zoneinfo import ZoneInfo
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from .core import CALENDARS, Monitor, Store, Telegram, utcnow, market_open


def create_app(data_dir=None):
    from pathlib import Path
    folder = Path(data_dir or os.environ.get('DATA_DIR', '/data'))
    folder.mkdir(parents=True, exist_ok=True)
    secret_file = folder / 'session.key'
    if not secret_file.exists():
        secret_file.write_text(secrets.token_hex(32))
        secret_file.chmod(0o600)
    app = Flask(__name__)
    app.config.update(SECRET_KEY=secret_file.read_text(), MAX_CONTENT_LENGTH=16*1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict')
    store = Store(folder / 'watchlist.sqlite3')
    telegram = Telegram(os.getenv('TELEGRAM_BOT_TOKEN',''), os.getenv('TELEGRAM_CHAT_ID',''))
    monitor = Monitor(store, telegram)
    app.extensions.update(store=store, monitor=monitor)

    @app.before_request
    def protect():
        password = os.getenv('WEB_PASSWORD','')
        if password and request.path != '/health':
            auth = request.authorization
            if not auth or not hmac.compare_digest(auth.username or '', 'admin') or not hmac.compare_digest(auth.password or '', password):
                return 'Authentification requise', 401, {'WWW-Authenticate':'Basic realm="Surveillance bourse"'}
        if request.method == 'POST':
            supplied = request.form.get('csrf', '')
            if not supplied or not hmac.compare_digest(supplied, session.get('csrf','')):
                abort(400, 'Session expirée : recharger la page.')
        session.setdefault('csrf', secrets.token_urlsafe(32))

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.template_filter('paris')
    def paris(value):
        if not value:
            return '—'
        return datetime.fromisoformat(value).astimezone(ZoneInfo('Europe/Paris')).strftime('%d/%m/%Y %H:%M')

    @app.get('/')
    def index():
        rows = store.rows()
        for row in rows:
            try:
                row['opened'] = market_open(row['market'], utcnow())
            except Exception:
                row['opened'] = False
        return render_template('index.html', rows=rows, markets=CALENDARS, events=store.events(),
                               telegram=telegram.configured, monitor=monitor, csrf=session['csrf'])

    @app.post('/save')
    def save():
        try:
            store.save(request.form.get('symbol',''),request.form.get('low'),request.form.get('high'),request.form.get('market'))
            monitor.wake.set()
            flash('Seuils enregistrés. La surveillance utilise cette nouvelle configuration.', 'ok')
        except ValueError as exc:
            flash(str(exc), 'error')
        return redirect(url_for('index'), code=303)

    @app.post('/delete')
    def delete():
        store.delete(request.form.get('symbol',''))
        flash('Ticker supprimé.', 'ok')
        return redirect(url_for('index'), code=303)

    @app.post('/refresh')
    def refresh():
        monitor.wake.set()
        flash('Actualisation demandée. Les alertes restent limitées aux séances ouvertes.', 'ok')
        return redirect(url_for('index'), code=303)

    @app.post('/telegram-test')
    def test_telegram():
        try:
            telegram.send('✅ NAS Market Watch : votre canal Telegram fonctionne. Aucun ordre envoyé.')
            flash('Message de test envoyé.', 'ok')
        except RuntimeError as exc:
            flash(str(exc), 'error')
        return redirect(url_for('index'), code=303)

    @app.get('/health')
    def health():
        return {'status': 'ok', 'monitor_error': monitor.worker_error}

    return app


def main():
    from waitress import serve
    app = create_app()
    threading.Thread(target=app.extensions['monitor'].loop, name='monitor', daemon=True).start()
    serve(app, host='0.0.0.0', port=8080, threads=4)


if __name__ == '__main__':
    main()
