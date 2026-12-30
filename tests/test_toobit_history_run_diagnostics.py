import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.run_toobit_history_archive import latest_archived_timestamp, matrix, parse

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
 def test_unchanged_feed_reports_latest_archived_timestamp(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/"BTC_USDT_PERPETUAL"/"1m"/"2026-12-30.csv"
   path.parent.mkdir(parents=True)
   with path.open("w",newline="") as handle:
    writer=csv.DictWriter(handle,fieldnames=("time","open"))
    writer.writeheader()
    writer.writerow({"time":1798632000000,"open":"1"})
   feed={"feed":"candle","symbol":"BTC-SWAP-USDT","interval":"1m"}
   with patch.dict(os.environ,{"FANDOGH_HISTORY_DIR":tmp}):
    value=latest_archived_timestamp(feed)
   self.assertTrue(value.startswith("2026-12-30T"))
if __name__=="__main__": unittest.main()
