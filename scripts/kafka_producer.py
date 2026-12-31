"""Send account events to Kafka, keyed by account ID.

Run:  uv run python scripts/kafka_producer.py
"""

import json
import uuid
from datetime import UTC, datetime

from confluent_kafka import Producer

TOPIC = "transfers"

producer = Producer(
    {
        "bootstrap.servers": "localhost:9094",  # the EXTERNAL door from your Mac
        "acks": "all",  # confirm only when all in-sync replicas have it
        "enable.idempotence": True,  # retries never create duplicates in Kafka
        "client.id": "ledgerlite-experiment-producer",
    }
)

# (account_id, owner, type, amount): the ORDER matters for each account
EVENTS = [
    (7, "Karthik", "deposit", "100.00"),
    (8, "Vattigunta", "deposit", "500.00"),
    (7, "Karthik", "deposit", "50.00"),
    (9, "Ravi", "deposit", "75.00"),
    (7, "Karthik", "withdrawal", "120.00"),  # only OK if both deposits came first
    (8, "Vattigunta", "withdrawal", "200.00"),
    (9, "Ravi", "withdrawal", "25.00"),
    (7, "Karthik", "withdrawal", "20.00"),
]


def on_delivery(err, msg):
    """Kafka calls this once per event: where did it land?"""
    if err is not None:
        print(f"FAILED: {err}")
        return
    print(
        f"key={msg.key().decode():>2}  ->  partition {msg.partition()}  "
        f"offset {msg.offset():>3}   {json.loads(msg.value())['type']}"
    )


for seq, (account_id, owner, event_type, amount) in enumerate(EVENTS, start=1):
    event = {
        "event_id": str(uuid.uuid4()),  # unique id: consumers use it to skip duplicates
        "account_id": account_id,
        "owner": owner,
        "type": event_type,
        "amount": amount,  # money as TEXT, never a float
        "seq": seq,
        "at": datetime.now(UTC).isoformat(),
    }
    producer.produce(
        TOPIC,
        key=str(account_id).encode(),  # THE KEY: same account -> same partition
        value=json.dumps(event).encode(),
        on_delivery=on_delivery,
    )
    producer.poll(0)  # let the client run delivery callbacks

producer.flush()  # wait until every event is confirmed by Kafka
print("all events sent")
