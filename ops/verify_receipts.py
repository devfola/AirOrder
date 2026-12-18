"""Read-only audit of the exported campaign against both original Fiber nodes."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import payments
import store


def verify(path):
    data=json.loads(path.read_text(encoding='utf-8'))
    order=data['campaigns'][0]
    fiber=payments.Fiber()
    nodes=fiber.identify()
    if nodes!=data['nodes'] or order['network']!=fiber.network:
        raise ValueError('Connect to the original pair of development nodes.')
    hashes=set()
    checks=[]
    earned=fees=0
    for slot in order['slots']:
        key=slot['paymentHash']
        if not key or key in hashes:
            raise ValueError('Each audited slot requires a distinct invoice.')
        hashes.add(key)
        station=payments.lookup(fiber.station,'get_invoice',key)
        buyer=payments.lookup(fiber.buyer,'get_payment',key)
        if not station or not buyer or buyer['payment_hash']!=key:
            raise ValueError('Both node records are required.')
        fiber.validate(station['invoice_address'],{'price':slot['amount'],'hash':key,'end':store.epoch(slot['end'])},nodes)
        pair=(station['status'],buyer['status'])
        expected={'paid':('Paid','Success'),'released':('Cancelled','Failed')}
        if expected.get(slot['payment'])!=pair and not (slot['payment']=='released' and pair==('Expired','Failed')):
            raise ValueError(f'Node states disagree with the receipt for airing {slot["number"]}.')
        if slot['payment']=='paid':
            earned+=slot['amount']
            fees+=payments.number(buyer['fee'])
        checks.append(dict(slot=slot['number'],paymentHash=key,station=pair[0],buyer=pair[1]))
    totals=order['totals']
    if not (earned==totals['earned'] and fees==totals['fees'] and not totals['held'] and not totals['reserved']
            and earned+fees+totals['available']==order['cap']):
        raise ValueError('The budget does not reconcile to the node receipts.')
    return dict(checkedUTC=store.utc(time.time()),network=fiber.network,campaign=order['id'],slots=checks,
                settledShannons=earned,routingFeeShannons=fees,availableShannons=totals['available'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    result=json.dumps(verify(args.manifest),indent=2)
    print(result)
    if args.out:
        args.out.write_text(result,encoding='utf-8')
