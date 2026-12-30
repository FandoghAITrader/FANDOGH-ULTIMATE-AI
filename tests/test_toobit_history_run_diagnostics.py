import unittest
from scripts.run_toobit_history_archive import matrix, parse
class Tests(unittest.TestCase):
 def test_matrix(self):
  self.assertEqual(len(matrix()),10)
 def test_no_new_is_not_error(self):
  self.assertEqual(parse({"symbol":"BTC-SWAP-USDT","interval":"1m","status":"NO_NEW_CLOSED_CANDLES"})["status"],"NO_NEW_CLOSED_CANDLES")
 def test_no_new_data_normalized(self):
  self.assertEqual(parse({"symbol":"XAU-SWAP-USDT","interval":"15m","status":"NO_NEW_DATA"})["status"],"NO_NEW_CLOSED_CANDLES")
 def test_error_market_identified(self):
  x=parse({"status":"ERROR","error":"BTC-SWAP-USDT 1m: timeout"})
  self.assertEqual((x["symbol"],x["status"]),("BTC-SWAP-USDT","ERROR"))
 def test_rows_and_latest(self):
  x=parse({"symbol":"BTC-SWAP-USDT","interval":"5m","status":"ARCHIVED","downloaded":4,"added":3,"last_candle_utc":"2026-12-30T12:00:00Z"})
  self.assertEqual((x["rows_fetched"],x["rows_appended"],x["latest_timestamp_utc"]),(4,3,"2026-12-30T12:00:00Z"))
if __name__=="__main__": unittest.main()
