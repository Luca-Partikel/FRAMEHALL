"""Libraries, their media items and versions, and watch progress (WP-B9, WP-B10).

A library is a named set of folders (roots) of one kind. A scan job walks
the roots, analyses new and changed files with the Media Engine and groups
them into items (movies, shows with seasons and episodes, music, videos);
each file is a version of an item. Every content query is filtered by the
active profile's restriction (``framehall.profiles.restrictions``).
"""
