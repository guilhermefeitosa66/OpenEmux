"""Import from your old setup: RetroArch and ES-DE (issue 1173).

Someone switching to OpenEmux has years of play time, favorites and ratings in
the frontend they used before. This package reads them and brings over what
matches a game already in the library:

* :mod:`.sources` finds the old setups in their usual places;
* :mod:`.retroarch` reads RetroArch's runtime logs and playlists;
* :mod:`.esde` reads ES-DE's ``gamelist.xml`` files and covers;
* :mod:`.matching` ties each entry to one game in the library, or says why not;
* :mod:`.plan` works out what would change, writes it, and undoes it.

Nothing here writes into the old setup: it is only ever read. No GTK.
"""
