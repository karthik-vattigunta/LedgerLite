## Week 4, Day 1: Why per-account ordering matters for balances

**The rule:** we use the account ID as the Kafka message key. Kafka sends every
event with the same key to the same partition, and a partition is read in order.
So all events for one account are processed in the order they happened.

**Why it matters:** a balance depends on the ORDER of events. Karthik has 100.00:
1. deposit +50     -> 150.00
2. withdraw -120   -> 30.00   (allowed)
Read in the wrong order: withdraw -120 first -> -20.00, a negative balance or a
wrongly rejected withdrawal. Same events, different order, different result.

**What Kafka guarantees:** order inside one partition only, not across the topic.
That is enough, because a balance only depends on its own account's events.
Other accounts still spread over partitions, so we keep the parallelism.

**What I observed:** with key = account ID, account 7's events were always in
partition 0 at increasing offsets, and the balance never went negative. With two
consumers in one group, each partition (so each account) had exactly one owner.
After a consumer stopped, the other took over from the last committed offset.

**Rules that come with it:**
- Delivery is at-least-once: commit the offset only AFTER processing, and make
  consumers idempotent (skip event_ids already seen).
- Store the consumer's state (balances, seen event_ids) together with its
  progress, in one database transaction. My in-memory experiment lost its
  balances on restart while the offsets were kept.
- Changing the number of partitions changes hash(key) % partitions, which moves
  keys to new partitions and can break ordering. Choose the count up front.