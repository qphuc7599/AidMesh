"""Post-run audit of representations without changing the original discrepancy report."""
import sys
from pathlib import Path
import pandas as pd
from scripts.frontier_physical import KEY
def check(path):
 def table(p):return pd.read_csv(p,float_precision='round_trip').set_index(KEY).sort_index()
 old=table('results/postreview_original_registry_20260910/holdout_analysis/confirmatory_run_summaries.csv')
 new=table(path/'confirmatory_run_summaries.csv')
 assert len(new)==600 and new.index.is_unique
 for col in sorted(set(old)&set(new)-{'event_checksum','registry_sha256'}):
  pd.testing.assert_series_equal(old.loc[new.index,col],new[col],check_exact=True)
 print("PASS: 600 matched rows, exact round-trip equality on all shared measurements.")
if __name__=='__main__':check(Path(sys.argv[1]))
