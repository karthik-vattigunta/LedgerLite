"""Read account events from Kafka and keep a running balance per account.

Run:  uv run python scripts/kafka_consumer.py --name A
Stop: Ctrl + C
"""

import argparse
import json
import time
from decimal import Decimal

from confluent_kafka import Consumer, KafkaError

parser = argparse.ArgumentParser()
parser.add_argument("--name", default="A", help="a label for this consumer")
parser.add_argument("--group", default="balances", help="the consumer group to join")
parser.add_argument("--slow", type=float, default=0.0, help="seconds to wait per event")
args = parser.parse_args()

consumer = Consumer(
    {
        "bootstrap.servers": "localhost:9094",
        "group.id": args.group,  # consumers with the same group SHARE the partitions
        "client.id": f"consumer-{args.name}",
        "auto.offset.reset": "earliest",  # a brand-new group starts at offset 0
        "enable.auto.commit": False,  # WE commit, and only after processing
    }
)

balances: dict[int, Decimal] = {}
seen_event_ids: set[str] = set()


def on_assign(consumer, partitions):
    print(f"[{args.name}] ASSIGNED partitions {[p.partition for p in partitions]}")


def on_revoke(consumer, partitions):
    print(f"[{args.name}] REVOKED  partitions {[p.partition for p in partitions]}")


consumer.subscribe(["transfers"], on_assign=on_assign, on_revoke=on_revoke)
print(
    f"[{args.name}] joined group '{args.group}', waiting for events... (Ctrl+C to stop)"
)

try:
    while True:
        msg = consumer.poll(1.0)  # wait up to 1 s for the next event
        if msg is None:
            continue
        if msg.error():
            if msg.error().code() != KafkaError._PARTITION_EOF:
                print(f"[{args.name}] error: {msg.error()}")
            continue

        event = json.loads(msg.value())

        # At-least-once delivery: the same event may arrive twice. Skip repeats.
        if event["event_id"] in seen_event_ids:
            print(f"[{args.name}] duplicate {event['event_id']} skipped")
        else:
            seen_event_ids.add(event["event_id"])
            account = event["account_id"]
            amount = Decimal(event["amount"])
            change = amount if event["type"] == "deposit" else -amount
            balances[account] = balances.get(account, Decimal("0.00")) + change
            flag = "  <-- NEGATIVE!" if balances[account] < 0 else ""
            print(
                f"[{args.name}] p{msg.partition()} off {msg.offset():>3}  "
                f"account {account} ({event['owner']}) {event['type']:>10} "
                f"{amount:>7}  ->  balance {balances[account]:>8}{flag}"
            )

        time.sleep(args.slow)
        # Commit AFTER processing: if we crash before this line, the event is read again.
        consumer.commit(message=msg, asynchronous=False)
except KeyboardInterrupt:
    pass
finally:
    consumer.close()  # leave the group cleanly, so Kafka rebalances right away
    print(f"[{args.name}] left the group. Final balances: {balances}")
