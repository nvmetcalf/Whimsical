"""Measure what each soundtrack actually sounds like, before and after.

"Soothing" and "harsh" are not numbers, but the things that cause them are.
A mix that reaches full scale is hard-clipped on the way to the sound card and
buzzes; a track with most of its energy above four kilohertz is piercing; a busy
tune with no silences in it has no room to be calm in.  This renders every theme
for real and measures the three of them that can be measured, so a change that
was meant to make the music gentler can be shown to have done it.
"""
import os
import sys
import wave

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import audio_generator  # noqa: E402

#: Share of the spectrum above this many hertz counts as harsh treble rather
#: than as air.  Below it a bell still sounds like a bell; above it it hisses.
TREBLE_HZ = 4000.0
#: Notes per second above which a melody has no room left to breathe in.
BUSY_NOTES_PER_SECOND = 3.2


def load(path):
    """
    Read a rendered WAV back as floating point samples.

    @param path: Path of the WAV that was just rendered
    @returns ``(samples, sample_rate)`` with samples in ``-1.0 .. 1.0``
    """
    with wave.open(path, "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frame = handle.readframes(handle.getnframes())
    raw = np.frombuffer(frame, dtype="<i2").astype(np.float64) / 32768.0
    if channels > 1:
        raw = raw.reshape(-1, channels).mean(axis=1)
    return raw, rate


def treble_share(samples, rate):
    """
    Measure how much of the energy sits up in the piercing register.

    @param samples: Mono samples in ``-1.0 .. 1.0``
    @param rate: Sample rate in hertz
    @returns Share of total spectral energy above :data:`TREBLE_HZ`
    """
    spectrum = np.abs(np.fft.rfft(samples)) ** 2
    freqs = np.fft.rfftfreq(samples.size, 1.0 / rate)
    total = float(spectrum.sum())
    if total <= 0.0:
        return 0.0
    return float(spectrum[freqs >= TREBLE_HZ].sum() / total)


def loudness(samples):
    """
    Report the peak, the share that hit the ceiling, and the average level.

    A peak at or over full scale means the mix was flattened on the way out, and
    even a handful of flattened samples is an audible buzz on a quiet track.

    @param samples: Mono samples in ``-1.0 .. 1.0``
    @returns ``(peak, clipped_share, root_mean_square)``
    """
    peak = float(np.max(np.abs(samples))) if samples.size else 0.0
    clipped = float(np.mean(np.abs(samples) >= 0.985)) if samples.size else 0.0
    rms = float(np.sqrt(np.mean(samples ** 2))) if samples.size else 0.0
    return peak, clipped, rms


#: The menu theme has to be brisk enough to feel like an invitation.
BRISK_MIN_BPM = 138.0
#: An exploration loop has to be slow enough to think, and look, and wander to.
MEDITATIVE_MAX_BPM = 82.0


def scale_pitches(spec):
    """
    The pitch classes a tune is actually drawn from.

    @param spec: An arrangement
    @returns Set of the twelve pitch classes the melody may use
    """
    key = int(spec['key_midi'])
    steps = audio_generator.SCALES[str(spec['scale'])]
    return {(key + int(step)) % 12 for step in steps}


def clashing_chords(spec):
    """
    Name every chord that puts a note outside the key the tune is in.

    This is the arithmetic behind "harsh notes".  A chord tone that the melody
    cannot use is a note the melody will eventually rub against, and the rub is
    worst when the two sit a semitone apart - which is exactly what happens when
    a dominant built with a major third is played under a pentatonic tune, the
    third of the chord sitting one semitone under the tonic the tune keeps coming
    home to.  Nothing here is a matter of taste: either the chord is spelled out
    of the key or it is not.

    @param spec: An arrangement to examine
    @returns List of ``"shape over degree"`` names of the offending chords
    """
    inside = scale_pitches(spec)
    key = int(spec['key_midi'])
    bad = []
    for shape, degree in spec['progression']:
        for step in audio_generator.CHORD_SHAPES[str(shape)]:
            tone = (key + int(degree) + int(step)) % 12
            if tone not in inside:
                bad.append("%s over +%d" % (shape, int(degree)))
                break
    return bad


def main():
    """
    Render every theme, measure it, and say whether it came out gentle.

    @returns Process exit code: 0 when nothing clips and nothing screams
    """
    problems = []
    print("%-20s %8s %7s %8s %7s %9s" % ("theme", "seconds", "peak",
                                         "clipped", "rms", "treble"))
    for name in audio_generator.MUSIC_TRACKS:
        spec = audio_generator.MUSIC_TRACKS[name][0]
        tempo = float(spec['tempo_bpm'])
        offenders = clashing_chords(spec)
        if offenders:
            problems.append("%s: %d chord(s) put a note outside their own key, "
                            "which is what a harsh note sounds like: %s"
                            % (name, len(offenders), ", ".join(offenders)))
        if name == "main_theme":
            if tempo < BRISK_MIN_BPM:
                problems.append("main_theme: %.0f BPM is a stroll, not an "
                                "invitation" % tempo)
        elif tempo > MEDITATIVE_MAX_BPM:
            problems.append("%s: %.0f BPM is too quick to wander quietly to"
                            % (name, tempo))
        path = audio_generator.ensure_music(name, force=True)
        samples, rate = load(path)
        peak, clipped, rms = loudness(samples)
        treble = treble_share(samples, rate)
        seconds = samples.size / float(rate)
        print("%-20s %8.1f %7.3f %8.4f %7.3f %8.1f%%"
              % (name, seconds, peak, clipped, rms, treble * 100.0))
        if peak > 1.0:
            problems.append("%s: the mix is over full scale, so it clips and "
                            "buzzes (peak %.3f)" % (name, peak))
        if clipped > 0.0002:
            problems.append("%s: %.2f%% of samples sit on the ceiling"
                            % (name, clipped * 100.0))
        if seconds < 60.0:
            problems.append("%s: only %.1f s long, under a minute"
                            % (name, seconds))
        if name == "main_theme":
            if treble > 0.10:
                problems.append("main_theme: %.1f%% of its energy is above %d Hz,"
                                " which is shrill rather than bright"
                                % (treble * 100.0, TREBLE_HZ))
        elif treble > 0.04:
            problems.append("%s: %.1f%% of its energy is above %d Hz, which is "
                            "too piercing to walk quietly to"
                            % (name, treble * 100.0, TREBLE_HZ))
    print()
    print("PROBLEMS:", problems if problems else "none")
    print("RESULT:", "PASS" if not problems else "FAIL")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
