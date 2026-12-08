"""Offline downloads: files the apps keep on the device to watch without the
server (contract handoff/backend/contracts/library-playback-downloads.md §5).

``original`` downloads are the library file itself; transcoded qualities
(``high``, ``medium``, ``low``, ``compatible``) come with the Media Engine's
download copies and answer ``501 not_implemented`` until then.
"""
