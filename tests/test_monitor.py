import tempfile,unittest
from datetime import datetime,timedelta,timezone
from app.core import Store,Monitor,validate,market_open,session_bounds,CALENDARS
from app.web import create_app
NOW=datetime(2026,12,1,11,tzinfo=timezone.utc)
class Sender:
 def __init__(self):self.messages=[];self.fail=False
 def send(self,message):
  if self.fail:raise RuntimeError('Telegram indisponible')
  self.messages.append(message)
class Tests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.store=Store(self.temp.name+'/test.db');self.store.save('STMPA.PA',37,42,'XPAR');self.sender=Sender();self.monitor=Monitor(self.store,self.sender)
 def tearDown(self):self.temp.cleanup()
 def apply(self,price,when=NOW,opened=True,snapshot=None):
  self.monitor.apply(snapshot or self.store.rows()[0],dict(price=price,currency='EUR',quote_at=when.isoformat(),close=39,close_date='2026-11-30'),NOW,opened)
 def test_thresholds_rearming(self):
  for p in (37,42,36,35,38,36,43,44):self.apply(p)
  self.assertEqual(len(self.sender.messages),3)
 def test_restart(self):
  self.apply(36);self.monitor=Monitor(Store(self.store.path),self.sender);self.apply(35);self.assertEqual(len(self.sender.messages),1)
 def test_edit_discards_inflight(self):
  old=self.store.rows()[0];self.store.save('STMPA.PA',35,44,'XPAR');self.apply(36,snapshot=old);self.assertFalse(self.sender.messages);self.apply(34);self.assertEqual(len(self.sender.messages),1)
 def test_noop_save(self):
  self.apply(36);self.store.save('STMPA.PA',37,42,'XPAR');self.apply(36);self.assertEqual(len(self.sender.messages),1)
 def test_delete_discards_inflight(self):
  old=self.store.rows()[0];self.store.delete('STMPA.PA');self.apply(36,snapshot=old);self.assertFalse(self.sender.messages);self.assertFalse(self.store.rows())
 def test_stale_future_closed(self):
  self.apply(36,NOW-timedelta(minutes=26));self.apply(36,NOW+timedelta(seconds=1));self.apply(36,opened=False);self.assertFalse(self.sender.messages)
 def test_retry_telegram(self):
  self.sender.fail=True;self.apply(36);self.assertEqual(self.store.rows()[0]['price'],36);self.assertEqual(self.store.rows()[0]['zone'],'inside');self.sender.fail=False;self.apply(36);self.assertEqual(len(self.sender.messages),1)
 def test_invalid(self):
  for lo,hi in [('nan',42),(37,'inf'),(42,37),(-1,42)]:
   with self.assertRaises(ValueError):validate('STMPA.PA',lo,hi,'XPAR')
  with self.assertRaises(ValueError):validate('<script>',1,2,'XPAR')
 def test_calendar(self):
  self.assertTrue(market_open('XPAR',NOW))
  for day in (5,25):self.assertFalse(market_open('XPAR',datetime(2026,12,day,11,tzinfo=timezone.utc)))
  self.assertEqual(session_bounds('XPAR',NOW)[0].hour,8)
  self.assertEqual(session_bounds('XPAR',datetime(2026,7,1,11,tzinfo=timezone.utc))[0].hour,7)
  self.assertFalse(market_open('XPAR',datetime(2026,12,24,16,tzinfo=timezone.utc)))
 def test_all_calendars(self):
  for name in CALENDARS:self.assertIsNotNone(session_bounds(name,NOW))
 def test_web(self):
  app=create_app(self.temp.name+'/web');app.testing=True;client=app.test_client();self.assertEqual(client.get('/').status_code,200);self.assertEqual(client.post('/save',data={}).status_code,400)
  with client.session_transaction() as s:csrf=s['csrf']
  r=client.post('/save',data=dict(csrf=csrf,symbol='STMPA.PA',low='37,5',high='42',market='XPAR'));self.assertEqual(r.status_code,303);self.assertIn(b'STMPA.PA',client.get('/').data)
  client.post('/delete',data=dict(csrf=csrf,symbol='STMPA.PA'));self.assertEqual(app.extensions['store'].rows(),[])
 def test_delete_recreate_ignores_old_request(self):
  old=self.store.rows()[0];self.store.delete('STMPA.PA');self.store.save('STMPA.PA',37,42,'XPAR');self.apply(36,snapshot=old);self.assertFalse(self.sender.messages)
 def test_provider_completed_close(self):
  from unittest.mock import patch
  from app.core import fetch_quote
  yesterday=datetime(2026,11,30,8,tzinfo=timezone.utc)
  payload={'chart':{'result':[{'meta':{'symbol':'STMPA.PA','regularMarketPrice':40,'regularMarketTime':NOW.timestamp(),'currency':'EUR'},'timestamp':[yesterday.timestamp(),NOW.timestamp()],'indicators':{'quote':[{'close':[39,40]}]}}]}}
  with patch('app.core.get_json',return_value=payload):
   q=fetch_quote('STMPA.PA','XPAR',NOW)
  self.assertEqual(q['close'],39);self.assertEqual(q['close_date'],'2026-11-30')
 def test_closed_market_does_not_fetch_unless_refresh(self):
  from unittest.mock import Mock
  fetch=Mock(side_effect=RuntimeError('test'))
  monitor=Monitor(self.store,self.sender,fetch)
  closed=datetime(2026,12,25,11,tzinfo=timezone.utc)
  monitor.check(closed);fetch.assert_not_called()
  monitor.check(closed,refresh_all=True);fetch.assert_called_once()
