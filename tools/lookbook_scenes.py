"""The scenes of the desktop lookbook gallery (issue 1246).

One scene per image of ``docs/design/`` that the desktop app or Big Picture
shows: its slug is the image's path under ``docs/design/img/`` without the
extension, and its function puts a freshly built window in the state the image
documents (see ``tools/lookbook_stage.py`` for what a scene gets). Adding a
component to the lookbook adds a scene here, then ``make lookbook-shots
ONLY=<slug>`` writes its images.

Nothing here imports the app at module level: the gallery points ``HOME`` at a
throwaway folder first, and the app's defaults are read at import.
"""

from dataclasses import dataclass, field

DESKTOP = (1280, 800)
BIG_PICTURE = (1280, 720)


@dataclass
class Scene:
    slug: str
    setup: object
    state: str = "default"
    size: tuple = DESKTOP
    themes: tuple = ("dark", "light")
    settle: float = 0.0
    crop: tuple = None
    config: dict = field(default_factory=dict)


SCENES = []


def scene(slug, **kwargs):
    def register(function):
        SCENES.append(Scene(slug, function, **kwargs))
        return function
    return register


# -- desktop: structure -----------------------------------------------------

@scene("desktop/window-overview", themes=("dark", "light", "nord", "gruvbox-light"), settle=2.0)
def window_overview(ctx):
    ctx.show("SFC", view_mode="cartridge")


@scene("desktop/toast", state="toast")
def toast(ctx):
    ctx.show("SFC", view_mode="cover")
    from gi.repository import Adw

    ctx.win.add_toast(Adw.Toast.new("Alien Planet Quest added to Favorites"))
