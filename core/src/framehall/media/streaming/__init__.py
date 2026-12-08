"""Playback sessions on the wire: the stream router and the transcode worker's jobs.

Unlike the rest of :mod:`framehall.media`, these modules use the database,
the job framework and Backend's playback sessions, so the package root never
imports them (``framehall.playback`` imports ``framehall.media``):

- :mod:`.streams` describes what a session streams (shared by both sides).
- :mod:`.jobs` runs FFmpeg for HLS sessions and sweeps ended streams on the
  transcode worker, which alone may write the transcode cache.
- :mod:`.router` serves ``/api/v1/stream/{session}/{token}/...`` in Core,
  which only reads the transcode cache.
"""
