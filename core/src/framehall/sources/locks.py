"""PostgreSQL advisory lock keys of the Source Manager, in one place.

Every key is a transaction lock (``pg_advisory_xact_lock``) and spells four
ASCII letters. A key must differ from every other advisory lock key in
Core: two parts that share one wait for each other, and can deadlock when
one of them also holds row locks the other needs (security note SC-1).
``tests/sources/test_lock_keys.py`` checks every key in ``framehall``.
"""

from typing import Final

TASK_LOCK: Final = 0x46485354
"""Starting lookups and refreshes ("FHST")."""
DISPATCH_LOCK: Final = 0x46485344
"""Dispatching downloads ("FHSD")."""
SUBSCRIPTIONS_LOCK: Final = 0x46485343
"""Creating subscriptions, for the cap on their number ("FHSC")."""
CYCLE_LOCK: Final = 0x46484359
"""One subscriptions cycle at a time ("FHCY")."""
CYCLE_SCHEDULE_LOCK: Final = 0x46484353
"""Keeping one waiting cycle job ("FHCS")."""
LANGUAGE_PAIR_LOCK: Final = 0x46484C56
"""First key of the two-key lock on one pair of language versions ("FHLV");
the second is the pair's hash (``downloads.versions.pair_lock_key``)."""
