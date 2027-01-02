"""Verify paired A3 primary estimates from individual outcomes."""
from pathlib import Path
import sys,json,hashlib
import numpy as np
import pandas as pd
def verify(path):
 for line in (path/'SHA256SUMS').read_text().splitlines():
  h,file=line.split('  ')
  assert hashlib.sha256((path/file).read_bytes()).hexdigest()==h
 d=pd.read_csv(path/'runs_by_seed.csv')
 expected=pd.read_csv('configs/todo_202701/A3/expected_cells.csv')
 pd.testing.assert_frame_equal(d[list(expected)],expected)
 assert len(d)==5880 and d.groupby(['context','seed']).request_hash.nunique().eq(1).all()
 assert (d.completed<=d.entitlements).all() and (d.handoffs-d.completed==d.physical_duplicate_exposure).all()
 assert (d.settled+d.conflicts==d.receipt_arrivals).all()
 assert (d.bytes_by_class.map(lambda v:sum(json.loads(v).values()))==d.bytes).all()
 assert (d.transfers-d.accepted_transfers-d.reclaimed==d.locked_value).all()
 t=pd.read_csv(path/'family_effects.csv')
 for metric in ['coverage','excess_per_1000']:
  a=d.pivot(index=['family','context','seed'],columns='policy',values=metric)
  for row in t[t.metric==metric].itertuples():
   x=(a.adatransfer-a[row.control]).loc[row.family]
   assert np.isclose(x.groupby(level='context' if row.family=='asturies' else 'seed').mean().mean(),row.delta)
 print('PASS: hashes, all 5880 keys, network bytes, outcomes and family effects')
if __name__=='__main__':verify(Path(sys.argv[1]))
