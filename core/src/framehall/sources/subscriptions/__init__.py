"""Subscriptions and monitoring (WP-S6, docs/sources/SUBSCRIPTIONS.md).

- ``model``: what a subscription wants, in which order, and when it checks
  again (pure logic).
- ``jobtypes``: the ``sources.monitor`` job (in the downloader) and the
  ``sources.subscriptions`` cycle (in the worker), with their payloads and
  results.
- ``service``: subscriptions and their items in the database, and the cycle.
"""
