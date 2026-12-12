"""Identity, format and creative direction domain. No paid provider operations."""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class FormatSpec:
    key: str
    name: str
    environment: str
    costume: str
    lighting: str
    camera: str
    timeline: str
    required_inputs: tuple[str, ...] = ("approved_identity", "approved_audio")
    performer_types: tuple[str, ...] = ("solo", "duo", "band", "ensemble", "choir", "orchestra")
    audio: str = "Approved stereo master; preserve original"
    render_profiles: tuple[str, ...] = ("uhd_24_16x9", "hd_30_16x9")
    quality_gates: tuple[str, ...] = (
        "identity",
        "costume",
        "instruments",
        "stage",
        "audio_sync",
        "rights",
        "human_review",
    )
    cost_model: str = "Local planning: no provider charge; media estimates require configured verified prices"
    deliverables: tuple[str, ...] = (
        "video",
        "thumbnail",
        "credits",
        "subtitles",
        "rights_report",
        "quality_report",
    )
    registry_version: int = 1


FORMATS = {
    f.key: f
    for f in [
        FormatSpec('music_video_motion', 'Music video — Motion', 'Selected cinematic scene locations', 'Locked on-screen artist wardrobe', 'Consistent cinematic lighting', 'Reviewed cinematic shots', 'Unique clips cover the approved song; visualizer looping is optional', required_inputs=('approved_audio', 'approved_storyboard')),
        FormatSpec('music_video_still','Music video — Still images','Theme-driven grand cinematic artwork','Optional subject styling','Elegant luminous light','One static composition or ordered image set','Hold one image or rotate images evenly across the full song',required_inputs=('approved_audio',)),
        FormatSpec(
            "cinematic_music_video",
            "Cinematic Music Video",
            "Original cinematic locations",
            "Story-specific cinematic wardrobe",
            "Motivated cinematic light",
            "Establishing frames and expressive close-ups",
            "Narrative scenes following song structure", required_inputs=("approved_audio",),
        ),
        FormatSpec(
            "hybrid_music_video",
            "Hybrid Story + Performance Video",
            "Alternating original narrative locations and performance set",
            "Coordinated story and performance looks",
            "Scene-matched cinematic lighting",
            "Alternate narrative and musician coverage",
            "Interleave story and performance",
        ),
        FormatSpec(
            "performance_music_video",
            "Performance-Only Music Video",
            "Original performance soundstage",
            "Coordinated contemporary performance wardrobe",
            "Key, fill and performance backlight",
            "Singer, instrument and ensemble coverage",
            "Song sections and performance coverage",
        ),
        FormatSpec(
            "studio_session",
            "Studio Session",
            "Premium timber-lined recording studio",
            "Tailored charcoal and muted earth-toned studio outfits",
            "Warm practical lamps and soft golden key light",
            "Intimate vocalist close-ups and instrument details",
            "Single session with introduction and credits",
        ),
        FormatSpec(
            "unplugged_concert",
            "Unplugged / Acoustic Session",
            "Intimate wooden acoustic theater with seated audience",
            "Cream linen and natural textured acoustic outfits",
            "Amber tungsten pools and soft audience light",
            "Gentle lateral movement and acoustic instrument close-ups",
            "Acoustic setlist with interludes and chapters",
        ),
        FormatSpec(
            "virtual_live_concert",
            "Virtual Live Concert",
            "Original reusable virtual theater stage",
            "Coordinated virtual concert performance outfits",
            "Programmed stage zones and controlled audience light",
            "Fixed stage positions with multicamera coverage",
            "Setlist, guest slots, applause, encore and chapters",
        ),
        FormatSpec(
            "festival_concert",
            "Festival Concert",
            "Original open-air festival stage with LED canopy",
            "Colorful festival layers and coordinated accent fabrics",
            "Sunset amber and vibrant festival light zones",
            "Wide stage, singer close-ups and overhead establishing frames",
            "Festival setlist with introductions, interludes and encore",
        ),
        FormatSpec(
            "arena_concert",
            "Arena Concert",
            "Original arena stage with audience and camera zones",
            "High-contrast arena performance wardrobe",
            "Large stage lighting zones and restrained LED patterns",
            "Long-lens close-ups and wide arena coverage",
            "Long-form setlist, encore and concert credits",
        ),
        FormatSpec(
            "recorded_live_concert",
            "Recorded Live Concert",
            "Actual venue from supplied camera footage",
            "Preserve documented recorded costumes",
            "Preserve and match actual recorded lighting",
            "Switch synchronized original camera coverage",
            "Synchronized multicamera recorded setlist",
            required_inputs=("approved_identity", "camera_footage", "audio_master", "venue_releases"),
        ),
        FormatSpec(
            "lyric_video",
            "Lyric Video",
            "Original designed lyric backgrounds",
            "Optional performer appearance; identity preserved if shown",
            "Legible contrast and stable background light",
            "Restrained lyric-safe framing",
            "Timed lyric sections and credits",
        ),
        FormatSpec(
            "visualizer",
            "Visualizer",
            "Original abstract or performance visual environment",
            "Optional coordinated visualizer wardrobe",
            "Beat-aware restrained light changes",
            "Stable frame with controlled visual motion",
            "Audio-driven visual loop sections",
        ),
        FormatSpec(
            "youtube_shorts",
            "YouTube Shorts",
            "Original vertical performance set",
            "Clear silhouette and coordinated vertical styling",
            "Face-friendly soft key light",
            "Vertical close-up with safe caption margins",
            "Short hook and end card",
            render_profiles=("hd_30_9x16",),
        ),
        FormatSpec(
            "promotional_trailer",
            "Promotional Trailer",
            "Selected approved production environments",
            "Reuse the approved production costumes",
            "Match approved source lighting",
            "Concise coverage and clear title-safe frames",
            "Teaser hook, montage and end card",
        ),
    ]
}


def formats():
    return [asdict(f) for f in FORMATS.values()]

