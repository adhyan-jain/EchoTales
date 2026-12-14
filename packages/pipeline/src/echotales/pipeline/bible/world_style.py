"""Neutral visual lead and scene-local context for design plans."""

STYLE_LEAD = (
    "painterly webtoon artwork, crisp ink linework, atmospheric lighting, "
    "full-bleed illustration"
)


def scene_style(segment, panel) -> dict:
    """Use only this scene's director-supplied place and panel mood."""
    return {
        "lead": STYLE_LEAD,
        "place": segment.place if segment else "",
        "mood": panel.emotion,
        "props": [],
    }
