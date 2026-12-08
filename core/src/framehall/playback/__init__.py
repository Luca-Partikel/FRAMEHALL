"""Playback sessions, stream tokens and their limits (WP-B10, with the Media Engine's M7-M9).

Backend owns the session table, the stream token, ending sessions with the
sign-in session or profile, and the limits. The Media Engine's stream router
and worker serve the files, playlists and segments on top of them.
"""
