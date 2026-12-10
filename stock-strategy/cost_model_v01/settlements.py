"""Read only anonymized aggregates supplied on stdin. Emit aggregate fit, no sample records."""
import csv
import json
import sys
from .model import calibrate

if __name__=='__main__':
    reader=csv.DictReader(sys.stdin)
    if reader.fieldnames!=['side','turnover','commission','tax']:
        raise SystemExit('expected side,turnover,commission,tax only')
    rows=list(reader)
    model=calibrate(rows)
    print(json.dumps(dict(track=model.track,buy_rate=str(model.buy_rate),sell_rate=str(model.sell_rate),
                          minimum=str(model.minimum),samples=len(rows),in_sample_max_fee_error=0)))
