"""Harness for the black-box end-to-end tests of FRAMEHALL.

The harness never imports the ``framehall`` package: it starts Core through
its command line and talks to it over HTTP only, like a client or an
operator would.
"""
