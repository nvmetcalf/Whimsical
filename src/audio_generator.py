"""
WHIMSICAL FOREST - Procedural Audio Generator

Everything the game hears is synthesised here from numpy plus the standard
library - no sample packs, no external services - and cached as 16 bit PCM WAV
files inside ``assets/audio/`` so the first launch after a checkout still makes
sound.

Two public layers:

``generate_melodic_sequence(spec)``
    Renders a full music loop from a compact arrangement description (tempo,
    key, chord progression, timbres, percussion). Both required tracks are
    built from it: the 132 BPM cheerful menu theme and the 90 BPM exploratory
    gameplay loop, each comfortably longer than the 60 s the design asks for.

``generate_sfx(name)``
    Renders one short effect (hover blip, UI click, happy discovery alert,
    victory fanfare, water splash, leaf rustle).

:class:`SoundManager`
    Owns the pygame mixer, streams music with ``pygame.mixer.music`` on a loop
    and plays effects on ordinary mixer channels. It degrades gracefully: when
    a machine has no audio device (CI, headless test runs) every method becomes
    a logged no-op instead of crashing the game.

The synthesis is deliberately soft-edged - low-pass filtered partials, gentle
attack/release envelopes and a light feedback delay - because the brief asks
for music that "does not sound harsh".
"""
import hashlib
import json
import math
import os
import random
import wave

import numpy as np
import pygame

import config
import logging_config

_logger = logging_config.get_logger("audio")

#: Sample rate every generated file is written at.
SAMPLE_RATE = int(config.AUDIO_SAMPLE_RATE)
#: Target peak level of a rendered buffer (leaves head-room for the mixer).
PEAK_LEVEL = 0.89
#: Extra seconds rendered past the end of a loop and folded back into the
#: beginning, which is what makes the rendered loop click-free and endless.
TAIL_SECONDS = 1.6


# ---------------------------------------------------------------------------
# Music theory helpers
# ---------------------------------------------------------------------------
#: Equal temperament reference: A4 = MIDI 69 = 440 Hz.
A4_MIDI = 69
A4_FREQUENCY = 440.0

#: Semitone offsets of the modes used by the two soundtracks.
SCALES = {
    'major': (0, 2, 4, 5, 7, 9, 11),
    'major_pentatonic': (0, 2, 4, 7, 9),
    'minor_pentatonic': (0, 3, 5, 7, 10),
    'lydian': (0, 2, 4, 6, 7, 9, 11),
    'dorian': (0, 2, 3, 5, 7, 9, 10),
}

#: Named chords as semitone stacks above a root.
CHORD_SHAPES = {
    'maj': (0, 4, 7),
    'maj7': (0, 4, 7, 11),
    'min': (0, 3, 7),
    'min7': (0, 3, 7, 10),
    'sus2': (0, 2, 7),
    'sus4': (0, 5, 7),
    'add9': (0, 4, 7, 14),
}


def midi_to_frequency(midi_note) -> float:
    """
    Convert a MIDI note number into its equal-tempered frequency.

    @param midi_note: MIDI note number (any numeric type)
    @returns Frequency in Hertz
    """
    return A4_FREQUENCY * (2.0 ** ((float(midi_note) - A4_MIDI) / 12.0))


def build_chord(root_midi: int, shape: str) -> list:
    """
    Spell a chord as absolute MIDI note numbers.

    @param root_midi: MIDI note number of the chord root
    @param shape: Key of :data:`CHORD_SHAPES`
    @returns Ascending list of MIDI note numbers
    """
    intervals = CHORD_SHAPES.get(shape, CHORD_SHAPES['maj'])
    return [int(root_midi + interval) for interval in intervals]


def scale_notes(root_midi: int, scale: str, octaves: int = 2) -> list:
    """
    List the MIDI notes of a scale spanning *octaves* octaves.

    @param root_midi: MIDI note the scale starts on
    @param scale: Key of :data:`SCALES`
    @param octaves: Number of octaves to generate
    @returns Ascending list of MIDI note numbers
    """
    steps = SCALES.get(scale, SCALES['major_pentatonic'])
    notes = []
    for octave in range(max(1, int(octaves))):
        for step in steps:
            notes.append(int(root_midi + octave * 12 + step))
    return notes


def nearest_scale_note(midi_note: int, pool: list) -> int:
    """
    Snap *midi_note* onto the closest pitch available in *pool*.

    Keeps a random walk melodic: the note stays near where the melody was
    heading while never leaving the scale.

    @param midi_note: Pitch the melody wanted to move to
    @param pool: Ascending list of permitted MIDI notes
    @returns Closest permitted MIDI note
    """
    if not pool:
        return int(midi_note)
    best = int(pool[0])
    best_distance = abs(best - int(midi_note))
    for note in pool:
        distance = abs(int(note) - int(midi_note))
        if distance < best_distance:
            best = int(note)
            best_distance = distance
    return best


# ---------------------------------------------------------------------------
# Oscillators and envelopes (numpy, vectorised)
# ---------------------------------------------------------------------------
def time_axis(seconds: float) -> np.ndarray:
    """
    Sample index timeline for a buffer of *seconds* length.

    @param seconds: Requested duration in seconds
    @returns Array of sample times in seconds
    """
    count = max(1, int(round(float(seconds) * SAMPLE_RATE)))
    return np.arange(count, dtype=np.float64) / float(SAMPLE_RATE)


def oscillator(frequency: float, times: np.ndarray, waveform: str = 'sine',
               vibrato_rate: float = 0.0, vibrato_depth: float = 0.0) -> np.ndarray:
    """
    Generate one oscillator waveform, optionally with vibrato.

    @param frequency: Pitch in Hertz
    @param times: Timeline produced by :func:`time_axis`
    @param waveform: ``sine``, ``triangle``, ``square``, ``saw``, ``organ``
        or ``bell``
    @param vibrato_rate: Vibrato speed in Hz (0 disables vibrato)
    @param vibrato_depth: Vibrato depth as a pitch wobble amount
    @returns Floating point mono buffer roughly in ``-1..1``
    """
    phase = 2.0 * math.pi * float(frequency) * times
    if vibrato_rate > 0.0 and vibrato_depth != 0.0:
        phase = phase + (float(vibrato_depth) / max(0.01, float(vibrato_rate))) \
            * np.sin(2.0 * math.pi * float(vibrato_rate) * times)
    kind = str(waveform or 'sine').lower()
    if kind == 'square':
        return np.sign(np.sin(phase))
    if kind == 'saw':
        return 2.0 * ((phase / (2.0 * math.pi)) % 1.0) - 1.0
    if kind == 'triangle':
        return 2.0 / math.pi * np.arcsin(np.sin(phase))
    if kind == 'organ':
        return (0.60 * np.sin(phase) + 0.25 * np.sin(2.0 * phase)
                + 0.10 * np.sin(3.0 * phase) + 0.05 * np.sin(4.0 * phase))
    if kind == 'bell':
        return (0.55 * np.sin(phase) + 0.25 * np.sin(2.0 * phase)
                + 0.12 * np.sin(3.01 * phase) + 0.08 * np.sin(5.4 * phase))
    return np.sin(phase)


def additive_tone(frequency: float, times: np.ndarray, harmonics=(1.0,),
                  waveform: str = 'sine', vibrato_rate: float = 0.0,
                  vibrato_depth: float = 0.0) -> np.ndarray:
    """
    Sum partials into one note, giving the plain waveforms a warmer timbre.

    @param frequency: Fundamental frequency in Hertz
    @param times: Timeline produced by :func:`time_axis`
    @param harmonics: Amplitude of each harmonic, starting at the fundamental
    @param waveform: Base oscillator shape used for the partials
    @param vibrato_rate: Vibrato speed in Hz
    @param vibrato_depth: Vibrato depth
    @returns Floating point mono buffer peaked to 1.0
    """
    if isinstance(harmonics, (int, float)):
        values = np.array([float(harmonics)], dtype=np.float64)
    else:
        values = np.asarray(harmonics or (1.0,), dtype=np.float64).ravel()
    total = np.zeros(times.shape, dtype=np.float64)
    for index, amplitude in enumerate(values, start=1):
        if abs(float(amplitude)) < 0.001:
            continue
        total += float(amplitude) * oscillator(frequency * index, times, waveform,
                                              vibrato_rate, vibrato_depth)
    peak = float(np.max(np.abs(total))) if total.size else 1.0
    if peak > 1.0:
        total /= peak
    return total


def adsr_envelope(length: int, attack: float, decay: float, sustain: float,
                  release: float) -> np.ndarray:
    """
    Build an attack/decay/sustain/release amplitude contour.

    The four times are fractions of the note length, so a 30 ms UI blip and a
    four bar pad share one formula. When *release* is zero the tail is still
    faded over the last 64 samples, which keeps loop points silent.

    @param length: Number of samples in the note
    @param attack: Fraction of the note spent fading in
    @param decay: Fraction spent dropping to the sustain level
    @param sustain: Steady-state level held between decay and release
    @param release: Fraction of the note spent fading out
    @returns Envelope array of *length* samples with values in ``0..1``
    """
    total = max(1, int(length))
    attack_fraction = max(0.0, min(0.9, float(attack)))
    decay_fraction = max(0.0, min(0.9, float(decay)))
    release_fraction = max(0.0, min(0.9, float(release)))
    sustain = float(max(0.0, min(1.0, float(sustain))))
    attack_samples = int(total * attack_fraction)
    decay_samples = int(total * decay_fraction)
    release_samples = int(total * release_fraction)
    envelope = np.ones(total, dtype=np.float64) * sustain
    release_start = 0
    if attack_samples > 0:
        envelope[:attack_samples] = np.linspace(0.0, 1.0, attack_samples,
                                                endpoint=False)
        remaining = total - attack_samples
        fade = min(decay_samples, remaining)
        if fade > 0:
            envelope[attack_samples:attack_samples + fade] = np.linspace(
                1.0, sustain, fade, endpoint=False)
        release_start = attack_samples + fade
    elif decay_samples > 0:
        envelope[:decay_samples] = np.linspace(1.0, sustain, decay_samples,
                                               endpoint=False)
        release_start = decay_samples
    if release_samples > 0:
        release_start = min(release_start, max(0, total - release_samples))
        fade_length = total - release_start
        if fade_length > 0:
            envelope[release_start:] = np.linspace(
                float(envelope[release_start]), 0.0, fade_length, endpoint=True)
    else:
        tail = min(64, total)
        envelope[-tail:] *= np.linspace(1.0, 0.0, tail, endpoint=True)
    return envelope


# ---------------------------------------------------------------------------
# Shared effects
# ---------------------------------------------------------------------------
def low_pass(samples: np.ndarray, cutoff_hz: float, order: int = 3) -> np.ndarray:
    """
    Attenuate everything above *cutoff_hz* with a Butterworth-shaped curve.

    Implemented in the frequency domain so a whole soundtrack is filtered in
    one pass - the design document asks for music that is not harsh, and the
    upper harmonics of square/saw partials are exactly what would make it so.

    @param samples: Input buffer
    @param cutoff_hz: -3 dB corner frequency in Hertz
    @param order: Filter steepness (1 = gentle, 5 = brick-wall-ish)
    @returns Filtered copy of *samples*
    """
    buffer = np.asarray(samples, dtype=np.float64)
    if buffer.size < 8 or cutoff_hz <= 0:
        return buffer
    corner = min(max(60.0, float(cutoff_hz)), SAMPLE_RATE * 0.48)
    spectrum = np.fft.rfft(buffer)
    frequencies = np.fft.rfftfreq(buffer.size, d=1.0 / float(SAMPLE_RATE))
    ratio = frequencies / corner
    response = 1.0 / np.sqrt(1.0 + ratio ** (2 * max(1, int(order))))
    return np.fft.irfft(spectrum * response, n=buffer.size)


def normalize(samples: np.ndarray, peak: float = PEAK_LEVEL) -> np.ndarray:
    """
    Scale *samples* so their loudest point sits at *peak*.

    @param samples: Input buffer
    @param peak: Desired absolute maximum
    @returns Gain adjusted copy of the buffer (silence passes through)
    """
    buffer = np.asarray(samples, dtype=np.float64)
    loudest = float(np.max(np.abs(buffer))) if buffer.size else 0.0
    if loudest <= 0.0001:
        return buffer
    return buffer * (float(peak) / loudest)


def delay_effect(samples: np.ndarray, delay_seconds: float = 0.24,
                 feedback: float = 0.30, mix: float = 0.35) -> np.ndarray:
    """
    Add a soft feedback delay, giving the little forest tunes some space.

    @param samples: Input buffer
    @param delay_seconds: Time between repeats
    @param feedback: Fraction of the delayed signal fed back into itself
    @param mix: Loudness of the repeats relative to the dry signal
    @returns Buffer with the delay mixed in
    """
    buffer = np.asarray(samples, dtype=np.float64).copy()
    if buffer.size == 0 or delay_seconds <= 0:
        return buffer
    stride = int(round(float(delay_seconds) * SAMPLE_RATE))
    if stride <= 0 or stride >= buffer.size:
        return buffer
    output = buffer.copy()
    weight = float(mix)
    gain = float(feedback)
    for tap in range(1, 7):
        offset = stride * tap
        if offset >= buffer.size:
            break
        output[offset:] += weight * buffer[:buffer.size - offset]
        weight *= gain
    return output


def wrap_loop(samples: np.ndarray, loop_samples: int) -> np.ndarray:
    """
    Fold the rendered release tail back onto the head of a music loop.

    The arrangement is rendered ``TAIL_SECONDS`` longer than the loop point so
    note releases can ring out; those extra samples are then *added* to the
    beginning of the buffer. The last bar therefore hands its reverb over to
    the first bar and the loop repeats endlessly without a click or a hole.

    @param samples: Buffer containing ``loop_samples + tail`` audio
    @param loop_samples: Number of samples that make up one loop
    @returns Exactly *loop_samples* samples, loop-safe
    """
    buffer = np.asarray(samples, dtype=np.float64)
    length = max(1, int(loop_samples))
    if buffer.size <= length:
        padded = np.zeros(length, dtype=np.float64)
        padded[:buffer.size] = buffer
        return padded
    head = buffer[:length].copy()
    tail = buffer[length:]
    head[:tail.size] += tail
    return head


def edge_fade(samples: np.ndarray, milliseconds: float = 8.0) -> np.ndarray:
    """
    Fade the first and last few milliseconds to silence.

    Kills sample-edge clicks on one-shot effects without audibly shortening
    them.

    @param samples: Input buffer
    @param milliseconds: Length of each fade in milliseconds
    @returns Faded copy of *samples*
    """
    buffer = np.asarray(samples, dtype=np.float64).copy()
    if buffer.size == 0:
        return buffer
    count = min(buffer.size // 2,
                max(1, int(SAMPLE_RATE * float(milliseconds) / 1000.0)))
    buffer[:count] *= np.linspace(0.0, 1.0, count, endpoint=False)
    buffer[-count:] *= np.linspace(1.0, 0.0, count, endpoint=True)
    return buffer


# ---------------------------------------------------------------------------
# Instruments
# ---------------------------------------------------------------------------
def render_note(midi_note: int, seconds: float, waveform: str = 'triangle',
                harmonics=(1.0, 0.35, 0.12), amplitude: float = 0.3,
                attack: float = 0.01, decay: float = 0.12, sustain: float = 0.65,
                release: float = 0.28, vibrato_rate: float = 0.0,
                vibrato_depth: float = 0.0, detune_cents: float = 0.0) -> np.ndarray:
    """
    Render one pitched note with additive partials and an ADSR contour.

    @param midi_note: MIDI pitch of the note
    @param seconds: Note duration in seconds
    @param waveform: Base oscillator shape (see :func:`oscillator`)
    @param harmonics: Per-harmonic amplitudes
    @param amplitude: Peak amplitude of the note
    @param attack: Attack length as a fraction of the note
    @param decay: Decay length as a fraction of the note
    @param sustain: Sustain level held between decay and release
    @param release: Release length as a fraction of the note
    @param vibrato_rate: Vibrato speed in Hz
    @param vibrato_depth: Vibrato depth
    @param detune_cents: Pitch offset in cents (used for chorus/detune)
    @returns Mono buffer ``seconds * SAMPLE_RATE`` samples long
    """
    duration = max(0.01, float(seconds))
    times = time_axis(duration)
    frequency = midi_to_frequency(midi_note) * (2.0 ** (float(detune_cents) / 1200.0))
    tone = additive_tone(frequency, times, harmonics, waveform, vibrato_rate,
                         vibrato_depth)
    envelope = adsr_envelope(times.size, attack, decay, sustain, release)
    return tone * envelope * float(amplitude)


def render_pad(chord: list, seconds: float, amplitude: float = 0.16,
               waveform: str = 'sine', detune_cents: float = 6.0) -> np.ndarray:
    """
    Render a soft chord pad: every note doubled with a slight detune.

    The detuned pair slowly beats against itself, which is what makes a pad
    sound warm rather than sterile.

    @param chord: MIDI notes of the chord
    @param seconds: Chord length in seconds
    @param amplitude: Combined peak amplitude
    @param waveform: Oscillator shape of each pad voice
    @param detune_cents: Cents of detune between the two pad voices
    @returns Mono buffer of the pad
    """
    duration = max(0.05, float(seconds))
    total = np.zeros(int(round(duration * SAMPLE_RATE)), dtype=np.float64)
    voices = len(chord) or 1
    per_note = float(amplitude) / voices
    for midi_note in chord:
        total += render_note(midi_note, duration, waveform=waveform,
                             harmonics=(1.0, 0.28, 0.08), amplitude=per_note,
                             attack=0.22, decay=0.25, sustain=0.75, release=0.45)
        total += render_note(midi_note, duration, waveform=waveform,
                             harmonics=(0.8, 0.18), amplitude=per_note * 0.7,
                             attack=0.28, decay=0.30, sustain=0.70, release=0.45,
                             detune_cents=detune_cents)
    return total


def render_sweep(seconds: float, start_hz: float, end_hz: float,
                 amplitude: float = 0.35, curve: float = 2.0,
                 harmonic: float = 0.25) -> np.ndarray:
    """
    Render a pitch sweep (the "bloop" of a retro blip, the thud of a kick).

    @param seconds: Sweep length in seconds
    @param start_hz: Frequency at the start of the sweep
    @param end_hz: Frequency at the end of the sweep
    @param amplitude: Peak amplitude
    @param curve: >1 biases the sweep towards the starting pitch
    @param harmonic: Amplitude of an octave-up partial added for clarity
    @returns Mono buffer of the sweep
    """
    duration = max(0.005, float(seconds))
    times = time_axis(duration)
    progress = times / duration
    shaped = progress ** max(0.1, float(curve))
    frequencies = float(start_hz) + (float(end_hz) - float(start_hz)) * shaped
    phase = 2.0 * math.pi * np.cumsum(frequencies) / float(SAMPLE_RATE)
    tone = np.sin(phase) + float(harmonic) * np.sin(2.0 * phase)
    envelope = np.exp(-4.0 * progress)
    return tone * envelope * float(amplitude)


def render_noise_burst(seconds: float, amplitude: float = 0.3,
                       decay: float = 5.0, cutoff_hz: float = 3200.0,
                       high_pass_hz: float = 0.0, seed: int = 7) -> np.ndarray:
    """
    Render a filtered noise burst (shakers, splashes, rustling leaves).

    @param seconds: Burst length in seconds
    @param amplitude: Peak amplitude
    @param decay: Exponential decay rate (bigger decays faster)
    @param cutoff_hz: Low-pass corner applied to the white noise
    @param high_pass_hz: Optional high-pass corner (0 disables it)
    @param seed: RNG seed so the same effect sounds identical every time
    @returns Mono buffer of the burst
    """
    duration = max(0.01, float(seconds))
    count = int(round(duration * SAMPLE_RATE))
    rng = random.Random(seed)
    noise = np.array([rng.uniform(-1.0, 1.0) for _ in range(count)], dtype=np.float64)
    # Averaging is a cheap low-pass that keeps the hiss soft and airy.
    smooth = int(max(1, SAMPLE_RATE / max(1.0, cutoff_hz / 3.0)))
    kernel = np.ones(smooth, dtype=np.float64) / float(smooth)
    noise = np.convolve(noise, kernel, mode='same')
    if high_pass_hz > 0:
        dull = low_pass(noise, high_pass_hz, order=1)
        noise = noise - dull
    times = np.linspace(0.0, duration, count, endpoint=False)
    envelope = np.exp(-float(decay) * times)
    return noise * envelope * float(amplitude)


# ---------------------------------------------------------------------------
# Arrangement engine
# ---------------------------------------------------------------------------
#: Complete default arrangement. Each soundtrack overrides the keys it needs
#: (see :data:`MAIN_THEME_SPEC` and :data:`GAMEPLAY_MUSIC_SPEC`).
DEFAULT_ARRANGEMENT = {
    'name': 'untitled',
    'tempo_bpm': 120.0,
    'beats_per_bar': 4,
    'subdivisions': 8,
    'key_midi': 62,
    'scale': 'major_pentatonic',
    'progression': (('maj', 0), ('maj', 7), ('min', 9), ('maj', 5)),
    'chord_octave': 0,
    'lead_octave': 12,
    'bass_octave': -12,
    'lead_waveform': 'triangle',
    'lead_harmonics': (1.0, 0.32, 0.10),
    'lead_amplitude': 0.30,
    'lead_vibrato_rate': 5.2,
    'lead_vibrato_depth': 0.55,
    'accompaniment': 'arpeggio',
    'accompaniment_waveform': 'organ',
    'accompaniment_harmonics': (1.0, 0.4, 0.15),
    'accompaniment_amplitude': 0.11,
    # A second, higher voice that answers the lead instead of doubling it.  Only
    # the menu theme asks for one; the exploration loop stays a two-voice affair
    # so it can go on for a minute without drawing attention to itself.
    'counter': 'none',
    'counter_octave': 24,
    'counter_waveform': 'bell',
    'counter_harmonics': (1.0,),
    'counter_amplitude': 0.0,
    'bass_waveform': 'triangle',
    'bass_harmonics': (1.0, 0.45, 0.12),
    'bass_amplitude': 0.20,
    'drums': 'soft',
    'drum_amplitude': 0.12,
    # Add the hiss of a closed hi-hat on the offbeats the shaker leaves empty.
    'hat_offbeat': False,
    'melody_density': 0.70,
    'melody_rests': 0.22,
    # How stubbornly the melody refuses to go low.  See :func:`plan_bar_melody`.
    'melody_lift': 0.0,
    'phrase_bars': 4,
    'low_pass_hz': 5200.0,
    'delay_seconds': 0.28,
    'delay_feedback': 0.26,
    'delay_mix': 0.26,
    'min_seconds': 65.0,
    'seed': 20260111,
}


def mix_at(buffer: np.ndarray, fragment: np.ndarray, start_sample: int) -> None:
    """
    Add *fragment* into *buffer* at *start_sample*, growing past the edge.

    Notes whose release rings past the loop point land in the extra tail
    region of the buffer, which :func:`wrap_loop` folds back to the front.

    @param buffer: Destination mono buffer (modified in place)
    @param fragment: Audio to mix in
    @param start_sample: Index in *buffer* the fragment starts at
    """
    start = int(start_sample)
    if start < 0:
        fragment = fragment[-start:]
        start = 0
    if start >= buffer.size or fragment.size == 0:
        return
    stop = min(buffer.size, start + fragment.size)
    buffer[start:stop] += fragment[:stop - start]


def plan_bar_melody(pool: list, chord_notes: list, tonic: int, slot_count: int,
                    density: float, rest_chance: float, rng, cursor: int,
                    final_slot: bool, lift: float = 0.0) -> list:
    """
    Improvise one bar of lead melody.

    The line is a constrained random walk over the scale: small steps most of
    the time, occasional leaps, chord tones on the strong beats and a landing
    on the tonic in the last bar of every four bar phrase, which is what gives
    a procedural tune recognizable phrasing instead of noise.

    @param pool: Ascending MIDI notes the melody may use
    @param chord_notes: MIDI notes of the chord sounding in this bar
    @param tonic: MIDI note the piece resolves onto
    @param slot_count: Number of melody slots (eighths) in the bar
    @param density: Chance that a slot starts a note
    @param rest_chance: Extra chance of leaving a slot empty for breath
    @param rng: Seeded :class:`random.Random` so a run is reproducible
    @param cursor: MIDI pitch the melody is currently sitting on
    @param final_slot: True when this is the last bar of a phrase
    @param lift: How far above the key the line is refused to sink, 0.0 to 1.0
        standing for an octave.  A sad tune wanders below its key and a happy one
        perches above it, so a lifted walk turns downwards into upwards and the
        melody keeps climbing towards the bright end of the scale.
    @returns ``(events, cursor)`` where events are
        ``(slot, midi_note, duration_slots)`` tuples
    """
    events = []
    pitch = nearest_scale_note(cursor, pool)
    index = pool.index(pitch) if pitch in pool else len(pool) // 2
    steps = (-2, -1, 1, 2, 1, -1, 3, -3, 2, 4, -4)
    floor_pitch = None
    if float(lift) > 0.0:
        floor_pitch = int(tonic) + int(round(12.0 * max(0.0, min(1.0,
                                                                float(lift)))))
    slot = 0
    while slot < slot_count:
        strong = slot % 2 == 0
        if rng.random() > density or (strong and rng.random() < rest_chance):
            slot += 1
            continue
        step = rng.choice(steps)
        if not strong:
            step = rng.choice((-1, 1))
        if floor_pitch is not None and pitch < floor_pitch and step < 0:
            step = -step
        index = max(0, min(len(pool) - 1, index + step))
        note = int(pool[index])
        if strong and rng.random() < 0.45 and chord_notes:
            note = min(chord_notes, key=lambda chord: abs(chord - note))
        if final_slot and slot >= slot_count - 2:
            note = int(min(pool, key=lambda candidate: abs(candidate - tonic)))
            index = pool.index(note)
        length = 1
        if strong and rng.random() < 0.35:
            length = 2
        if slot + length > slot_count:
            length = slot_count - slot
        events.append((slot, note, length))
        pitch = note
        slot += length
    return events, int(pool[index])


def generate_melodic_sequence(spec: dict = None) -> np.ndarray:
    """
    Render a complete, seamless music loop from an arrangement description.

    Every bar is built from independent voices:

    * **lead** - improvised pentatonic melody (:func:`plan_bar_melody`),
    * **accompaniment** - arpeggio, offbeat stabs or held pad of the chord,
    * **counter** - optional high bell answering the lead on the offbeats,
    * **bass** - root/fifth pattern one or two octaves below the chord,
    * **drums** - optional sweep kick plus filtered-noise shaker/snare/hats.

    The result is delayed, DC balanced and low-pass filtered before being peak
    normalised, so it stays clean and pleasant across the loop point.

    @param spec: Arrangement keywords overriding :data:`DEFAULT_ARRANGEMENT`
    @returns Mono float buffer of at least ``spec['min_seconds']`` of audio
        scaled to :data:`PEAK_LEVEL`
    """
    arrangement = dict(DEFAULT_ARRANGEMENT)
    arrangement.update(spec or {})
    tempo = max(40.0, float(arrangement['tempo_bpm']))
    beats_per_bar = max(1, int(arrangement['beats_per_bar']))
    subdivisions = max(beats_per_bar, int(arrangement['subdivisions']))
    beat_seconds = 60.0 / tempo
    bar_seconds = beat_seconds * beats_per_bar
    slot_seconds = bar_seconds / subdivisions
    phrase = max(1, int(arrangement['phrase_bars']))
    min_seconds = max(1.0, float(arrangement['min_seconds']))
    bars = int(math.ceil(min_seconds / bar_seconds))
    bars += (-bars) % phrase                      # always end on a full phrase
    loop_seconds = bar_seconds * bars
    tail_samples = int(round(TAIL_SECONDS * SAMPLE_RATE))
    loop_samples = int(round(loop_seconds * SAMPLE_RATE))
    buffer = np.zeros(loop_samples + tail_samples, dtype=np.float64)

    key = int(arrangement['key_midi'])
    lead_key = key + int(arrangement['lead_octave'])
    pool = scale_notes(lead_key, arrangement['scale'], octaves=3)
    tonic = int(lead_key)
    swing = float(arrangement.get('swing', 0.0))
    rng = random.Random(int(arrangement['seed']))
    cursor = int(min(pool, key=lambda note: abs(note - (tonic + 4))))
    lead_chord_offset = int(arrangement['lead_octave'])

    for bar_index in range(bars):
        shape, offset = arrangement['progression'][bar_index
                                                   % len(arrangement['progression'])]
        chord_root = key + int(arrangement['chord_octave']) + int(offset)
        chord = build_chord(chord_root, shape)
        bar_start_sample = int(round(bar_index * bar_seconds * SAMPLE_RATE))
        last_of_phrase = (bar_index % phrase) == phrase - 1

        # -- bass -----------------------------------------------------------
        bass_root = chord_root + int(arrangement['bass_octave'])
        bass_pattern = str(arrangement.get('bass_pattern', 'root_fifth'))
        if bass_pattern == 'whole':
            mix_at(buffer, render_note(
                bass_root, bar_seconds * 0.98,
                waveform=arrangement['bass_waveform'],
                harmonics=arrangement['bass_harmonics'],
                amplitude=arrangement['bass_amplitude'],
                attack=0.06, decay=0.25, sustain=0.7, release=0.35),
                bar_start_sample)
        else:
            for beat in range(beats_per_bar):
                note = bass_root if beat % 2 == 0 else bass_root + 7
                if bass_pattern == 'bounce' and beat == beats_per_bar - 1:
                    note = bass_root + 12
                start = bar_start_sample + int(round(beat * beat_seconds
                                                     * SAMPLE_RATE))
                mix_at(buffer, render_note(
                    note, beat_seconds * 0.85,
                    waveform=arrangement['bass_waveform'],
                    harmonics=arrangement['bass_harmonics'],
                    amplitude=arrangement['bass_amplitude'],
                    attack=0.008, decay=0.2, sustain=0.55, release=0.3), start)

        # -- accompaniment ----------------------------------------------------
        style = str(arrangement['accompaniment'])
        accompaniment_gain = float(arrangement['accompaniment_amplitude'])
        if style == 'pad':
            mix_at(buffer, render_pad(chord, bar_seconds * 0.99,
                                      amplitude=accompaniment_gain * 1.4,
                                      waveform=arrangement['accompaniment_waveform']),
                   bar_start_sample)
        elif style == 'arpeggio':
            pattern = list(chord) + list(chord[-2:0:-1])
            for slot in range(subdivisions):
                note = pattern[slot % len(pattern)] + lead_chord_offset // 2
                start = bar_start_sample + int(round(
                    (slot + (swing if slot % 2 else 0.0)) * slot_seconds
                    * SAMPLE_RATE))
                mix_at(buffer, render_note(
                    note, slot_seconds * 1.5,
                    waveform=arrangement['accompaniment_waveform'],
                    harmonics=arrangement['accompaniment_harmonics'],
                    amplitude=accompaniment_gain,
                    attack=0.004, decay=0.25, sustain=0.35, release=0.4), start)
        elif style == 'offbeat':
            for beat in range(beats_per_bar):
                start = bar_start_sample + int(round((beat + 0.5) * beat_seconds
                                                     * SAMPLE_RATE))
                chord_pad = render_pad(chord, beat_seconds * 0.42,
                                       amplitude=accompaniment_gain,
                                       waveform=arrangement['accompaniment_waveform'])
                mix_at(buffer, chord_pad, start)

        # -- counter-melody -----------------------------------------------------
        counter = str(arrangement.get('counter', 'none'))
        counter_gain = float(arrangement.get('counter_amplitude', 0.0))
        if counter != 'none' and counter_gain > 0.0:
            # The bells answer the lead rather than shadowing it: they come in on
            # the offbeats, they take only notes the chord under them contains, and
            # they walk up the chord as the bar goes on so a repeated bar still
            # sounds like somebody is playing rather than a loop being repeated.
            bell_lift = int(arrangement.get('counter_octave', 24))
            answers = [chord[0] + bell_lift]
            answers += [note + bell_lift for note in chord[1:]]
            answers.append(chord[0] + bell_lift + 12)
            for slot in range(1, subdivisions, 2):
                note = answers[(slot // 2 + bar_index) % len(answers)]
                start = bar_start_sample + int(round(
                    (slot + swing) * slot_seconds * SAMPLE_RATE))
                mix_at(buffer, render_note(
                    note, slot_seconds * 1.4,
                    waveform=arrangement.get('counter_waveform', 'bell'),
                    harmonics=arrangement.get('counter_harmonics', (1.0,)),
                    amplitude=counter_gain * (1.0 if slot % 4 == 1 else 0.72),
                    attack=0.002, decay=0.18, sustain=0.10, release=0.34), start)

        # -- lead -------------------------------------------------------------
        voiced_chord = [note + lead_chord_offset for note in chord]
        events, cursor = plan_bar_melody(
            pool, voiced_chord, tonic, subdivisions,
            float(arrangement['melody_density']),
            float(arrangement['melody_rests']), rng, cursor, last_of_phrase,
            float(arrangement.get('melody_lift', 0.0)))
        for slot, note, length in events:
            start = bar_start_sample + int(round(
                (slot + (swing if slot % 2 else 0.0)) * slot_seconds * SAMPLE_RATE))
            duration = max(0.05, slot_seconds * length * 0.94)
            mix_at(buffer, render_note(
                note, duration,
                waveform=arrangement['lead_waveform'],
                harmonics=arrangement['lead_harmonics'],
                amplitude=arrangement['lead_amplitude'],
                attack=0.012, decay=0.16, sustain=0.62, release=0.30,
                vibrato_rate=arrangement['lead_vibrato_rate'],
                vibrato_depth=arrangement['lead_vibrato_depth']), start)

        # -- percussion ---------------------------------------------------------
        drum_style = str(arrangement['drums'])
        if drum_style != 'none':
            amplitude = float(arrangement['drum_amplitude'])
            for beat in range(beats_per_bar):
                start = bar_start_sample + int(round(beat * beat_seconds
                                                     * SAMPLE_RATE))
                if beat in (0, beats_per_bar // 2):
                    mix_at(buffer, render_sweep(0.16, 132.0, 52.0,
                                                amplitude=amplitude * 1.5,
                                                curve=1.6), start)
                elif drum_style == 'chip':
                    mix_at(buffer, render_noise_burst(
                        0.11, amplitude=amplitude * 1.05, decay=32.0,
                        cutoff_hz=5200.0, high_pass_hz=900.0,
                        seed=int(arrangement['seed']) + bar_index * 4 + beat), start)
            for slot in range(0, subdivisions, 2):
                start = bar_start_sample + int(round(slot * slot_seconds * SAMPLE_RATE))
                mix_at(buffer, render_noise_burst(
                    0.045, amplitude=amplitude * 0.42, decay=52.0,
                    cutoff_hz=8200.0, high_pass_hz=3000.0,
                    seed=int(arrangement['seed']) + 977 + bar_index * 8 + slot), start)
            if arrangement.get('hat_offbeat'):
                # The shaker marks the beat and the hat fills the gap between two
                # beats with a shorter, brighter tick.  A band that only ever lands
                # on the beat marches; one that answers it in between skips, and
                # skipping is what an upbeat tune sounds like.
                for slot in range(1, subdivisions, 2):
                    start = bar_start_sample + int(round(
                        (slot + swing) * slot_seconds * SAMPLE_RATE))
                    mix_at(buffer, render_noise_burst(
                        0.03, amplitude=amplitude * 0.34, decay=76.0,
                        cutoff_hz=9400.0, high_pass_hz=4800.0,
                        seed=int(arrangement['seed']) + 1777
                        + bar_index * 8 + slot), start)

    buffer = delay_effect(buffer, arrangement['delay_seconds'],
                          arrangement['delay_feedback'], arrangement['delay_mix'])
    loop = wrap_loop(buffer, loop_samples)
    loop = loop - float(np.mean(loop))            # kill any DC offset
    loop = low_pass(loop, float(arrangement['low_pass_hz']))
    loop = normalize(loop, PEAK_LEVEL)
    _logger.info("Rendered %s: %.1f s of audio, %d bars at %.0f bpm",
                 str(arrangement['name']), loop.size / float(SAMPLE_RATE),
                 bars, tempo)
    return loop


# ---------------------------------------------------------------------------
# The two soundtracks the design document asked for, and three more to explore
# ---------------------------------------------------------------------------
#: Menu theme: 145 BPM, D major pentatonic, a bouncy bass that walks up an octave
#: instead of rumbling two octaves down, a chip snare on the backbeat, offbeat
#: hats, and a bell voice tinkling on the eighths the melody leaves empty.
#: Rendered length is a whole number of four bar phrases above
#: :data:`config.MAIN_THEME_MIN_SECONDS`.
#:
#: What used to make this track sound like a fantasy trailer rather than a
#: morning: the bass sat two octaves under the chord (a 73 Hz rumble, which is the
#: register of an approaching army), a minor chord sat in the middle of every bar
#: pair, nothing but a kick drum kept time, the lead wobbled with vibrato (which
#: reads as mourning at slow tempos), and the whole thing was washed in echo.
#: Every one of those is a choice, and every one has been un-made here.
#:
#: What made it harsh was subtler, and it is why the harmony below looks the way
#: it does.  A dominant spelled with a major third puts C# underneath a tune that
#: keeps coming home to D, and those two are a semitone apart.  That interval is
#: most of what a person means when they say a cheerful tune has a harsh note in
#: it, and no amount of turning things down fixes it.  So every chord here is
#: spelled out of the pentatonic scale the melody is actually drawn from, and the
#: dominant arrives as a suspension instead of a major triad - which is why it
#: still lifts, and no longer rubs.
MAIN_THEME_SPEC = {
    'name': 'music_main_theme',
    'tempo_bpm': float(config.MAIN_THEME_BPM),
    'key_midi': 62,
    'scale': 'major_pentatonic',
    # Home, a suspended second, home, a suspended dominant, home, one bar of the
    # relative minor, and back to a suspended dominant - landing on an added ninth
    # where a plain tonic would, because the ninth is the note that makes a chord
    # sound like a music box rather than a fanfare.  Not one of these chords holds
    # a note the tune cannot use, so melody and harmony cannot step on each other;
    # and because it closes on a suspension rather than a cadence, the loop can go
    # round again without ever sounding like it had finished.
    'progression': (('add9', 0), ('sus2', 2), ('maj', 0), ('sus4', 7),
                    ('add9', 0), ('min7', 9), ('sus2', 7), ('sus4', 7)),
    'chord_octave': 0,
    'lead_octave': 12,
    'bass_octave': -12,
    'bass_pattern': 'bounce',
    'lead_waveform': 'triangle',
    'lead_harmonics': (1.0, 0.30, 0.09, 0.03),
    'lead_amplitude': 0.27,
    'lead_vibrato_rate': 6.2,
    'lead_vibrato_depth': 0.22,
    'accompaniment': 'arpeggio',
    'accompaniment_waveform': 'organ',
    'accompaniment_harmonics': (1.0, 0.45, 0.18),
    'accompaniment_amplitude': 0.11,
    # The answering bell an octave over the lead rather than two.  Two octaves up
    # is where a bell stops being a bell and starts being a warning: it lands in
    # the register the ear is most sensitive to, which is why a track can be
    # described as cheerful and harsh in the same breath.  An octave lower it is
    # still the sparkle that makes this one a music box, and it is no longer the
    # thing that makes people turn the menu down.
    'counter': 'bell',
    'counter_octave': 12,
    'counter_waveform': 'bell',
    'counter_harmonics': (1.0,),
    'counter_amplitude': 0.06,
    'bass_waveform': 'triangle',
    'bass_harmonics': (1.0, 0.42, 0.10),
    'bass_amplitude': 0.19,
    'drums': 'chip',
    'drum_amplitude': 0.09,
    'hat_offbeat': True,
    'melody_density': 0.80,
    'melody_rests': 0.13,
    'melody_lift': 0.75,
    # The most swing of any track here: a straight grid is how a march is played,
    # and a lifted offbeat is how a tune is played by somebody enjoying it.
    'swing': 0.15,
    # This is still the brightest thing in the game - it is supposed to sound like
    # morning - but the filter used to stand open to 8 kHz, and everything above
    # about 5 kHz on a chip snare and a high bell is heard as hiss rather than as
    # sparkle.
    'low_pass_hz': 5800.0,
    'delay_seconds': 60.0 / float(config.MAIN_THEME_BPM) / 2.0,
    'delay_feedback': 0.18,
    'delay_mix': 0.16,
    'min_seconds': float(config.MAIN_THEME_MIN_SECONDS),
    'seed': 20260111,
}

#: Gameplay theme: 71 BPM, A dorian for a gentle "wandering the woods" feel, held
#: pads, one long bass note to the bar and no percussion at all, so that nothing
#: in the track is asking the player to do anything.
#:
#: Meditative is mostly negative space, so the tune was thinned out far more than
#: it was retuned: about a third of the notes it used to play are gone, and the
#: silence they left is where the walking actually happens.  The bass came up an
#: octave off the rumble it sat in, because a note you feel rather than hear does
#: not calm anybody - it just makes the rest of the mix muddy.
GAMEPLAY_MUSIC_SPEC = {
    'name': 'music_gameplay_loop',
    'tempo_bpm': float(config.GAMEPLAY_MUSIC_BPM),
    'key_midi': 57,
    'scale': 'dorian',
    # Am7 - D - Cmaj7 - G, every note of it standing in A dorian already.  The
    # chord that used to sit here third from the tonic was a minor seventh, which
    # drags an E flat into a scale whose next note up is E natural: a semitone
    # apart from the D a bar later and a whole tone of grit in the middle of the
    # calmest track in the game.  A major seventh on the same degree is the chord
    # that should have been there - same root, no argument with anything.
    'progression': (('min7', 0), ('maj', 5), ('maj7', 3), ('maj', 10)),
    'chord_octave': 0,
    'lead_octave': 12,
    'bass_octave': -12,
    'bass_pattern': 'whole',
    'lead_waveform': 'sine',
    'lead_harmonics': (1.0, 0.14, 0.03),
    'lead_amplitude': 0.19,
    # Slow vibrato.  Fast vibrato at a slow tempo is a cry; slow vibrato at a slow
    # tempo is just a note being alive.
    'lead_vibrato_rate': 3.1,
    'lead_vibrato_depth': 0.3,
    'accompaniment': 'pad',
    'accompaniment_waveform': 'triangle',
    'accompaniment_harmonics': (1.0, 0.22, 0.06),
    'accompaniment_amplitude': 0.10,
    'bass_waveform': 'sine',
    'bass_harmonics': (1.0, 0.18, 0.03),
    'bass_amplitude': 0.16,
    'drums': 'none',
    'drum_amplitude': 0.0,
    'melody_density': 0.36,
    'melody_rests': 0.50,
    'melody_lift': 0.3,
    'swing': 0.0,
    # Six bars before the tune comes home instead of four, so the ear stops
    # predicting the next landing and starts drifting instead.
    'phrase_bars': 6,
    'low_pass_hz': 2900.0,
    'delay_seconds': 0.62,
    'delay_feedback': 0.34,
    'delay_mix': 0.38,
    'min_seconds': float(config.GAMEPLAY_MUSIC_MIN_SECONDS),
    'seed': 770219,
}

#: The three exploration loops beyond the first, so that the second, third and
#: fourth island of an archipelago do not greet a player with the same seven
#: minutes they have already walked to.  The design document asks for music that
#: is soothing and encourages exploration, which all four are; what differs is
#: what they are soothing *about*.
#:
#: Each is a different song rather than one song re-tooled: the mode changes
#: (lydian, minor pentatonic, major pentatonic), the tempo changes by more than a
#: player could name but will still feel, the register changes, which voices are
#: present changes, and the phrase length changes so a tune does not have to
#: resolve on the same fourth bar every time.  All of them keep the lead off the
#: square and saw waves, which are the two timbres that turn pleasant into harsh,
#: and none of them puts a chord a tritone from the tonic, which is the other way
#: a quiet track goes wrong.
#:
#: Sunlit shallows: 78 BPM, C lydian, a slow arpeggio under the lead and a bell
#: answering it an octave up.  The brightest of the four, and the warmest - it is
#: the same water, seen at midday rather than at the moment you step in.
#:
#: This one used to rock.  Chord stabs on every offbeat, a soft snare, a hi-hat on
#: the beats the shaker left, and a swing that pulled the whole thing sideways:
#: four separate ways of telling the body to move, in a track whose job is to let
#: the player stand still and look at something.  All four are gone.  What is left
#: of the shallows is the lydian fourth and the bell, which were the two things
#: doing the actual work.
GAMEPLAY_SHALLOWS_SPEC = {
    'name': 'music_shallows',
    'tempo_bpm': float(config.GAMEPLAY_SHALLOWS_BPM),
    'key_midi': 60,
    'scale': 'lydian',
    # Nothing here sits a tritone from C, and now nothing here sits outside the
    # scale either.  The two chords that used to lean on C# - an added ninth and a
    # major on the fourth - were a semitone away from the D the tune keeps passing
    # through, which is the same rub the menu theme had and no more welcome here.
    # Minor sevenths on the sixth and second do the same harmonic walking with
    # nothing to rub against.  The sus2 is still the chord that makes it sound
    # open rather than merely happy, refusing to say major or minor either way.
    'progression': (('maj', 0), ('sus2', 7), ('min7', 9), ('maj7', 0),
                    ('min7', 4), ('sus2', 2), ('maj', 7), ('maj7', 0)),
    'chord_octave': 0,
    'lead_octave': 12,
    'bass_octave': -12,
    'bass_pattern': 'root_fifth',
    'lead_waveform': 'triangle',
    'lead_harmonics': (1.0, 0.20, 0.05, 0.01),
    'lead_amplitude': 0.20,
    'lead_vibrato_rate': 3.4,
    'lead_vibrato_depth': 0.28,
    'accompaniment': 'arpeggio',
    'accompaniment_waveform': 'organ',
    'accompaniment_harmonics': (1.0, 0.28, 0.08),
    'accompaniment_amplitude': 0.09,
    'counter': 'bell',
    'counter_octave': 12,
    'counter_waveform': 'bell',
    'counter_harmonics': (1.0,),
    'counter_amplitude': 0.045,
    'bass_waveform': 'triangle',
    'bass_harmonics': (1.0, 0.26, 0.05),
    'bass_amplitude': 0.15,
    'drums': 'none',
    'drum_amplitude': 0.0,
    'hat_offbeat': False,
    'melody_density': 0.42,
    'melody_rests': 0.44,
    'melody_lift': 0.35,
    'swing': 0.0,
    'phrase_bars': 8,
    'low_pass_hz': 3500.0,
    'delay_seconds': 0.54,
    'delay_feedback': 0.30,
    'delay_mix': 0.34,
    'min_seconds': float(config.GAMEPLAY_MUSIC_MIN_SECONDS),
    'seed': 812447,
}

#: Still hollow: 63 BPM, E minor pentatonic, eight bars before the tune comes
#: home, held pads, one long bass note to the bar, and no percussion.  The
#: darkest and slowest of the four, and the one that stays furthest out of the way
#: of a player who is concentrating on something.
GAMEPLAY_HOLLOW_SPEC = {
    'name': 'music_hollow',
    'tempo_bpm': float(config.GAMEPLAY_HOLLOW_BPM),
    'key_midi': 52,
    'scale': 'minor_pentatonic',
    # The comment here always claimed every chord was built from notes the scale
    # already contained.  Three of them were not.  A major on the seventh brings
    # in D sharp, a minor on the sixth brings in C natural, and an added ninth on
    # the tonic brings in F sharp - and a pentatonic tune is made of exactly the
    # five notes those three chords are a semitone away from, so every bar turn
    # came with a small argument in it.  What is left is the whole chord palette a
    # minor pentatonic actually supports: the tonic, the flat-major third, and
    # suspensions on the fourth, which is few chords, repeated, and the point of
    # the whole track.
    'progression': (('min7', 0), ('maj', 3), ('sus2', 5), ('min7', 0),
                    ('maj', 3), ('sus4', 5), ('min', 0), ('min7', 0)),
    'chord_octave': 0,
    'lead_octave': 12,
    'bass_octave': -12,
    'bass_pattern': 'whole',
    'lead_waveform': 'triangle',
    'lead_harmonics': (1.0, 0.14, 0.03),
    'lead_amplitude': 0.18,
    'lead_vibrato_rate': 2.8,
    'lead_vibrato_depth': 0.4,
    'accompaniment': 'pad',
    'accompaniment_waveform': 'triangle',
    'accompaniment_harmonics': (1.0, 0.2, 0.05),
    'accompaniment_amplitude': 0.10,
    'bass_waveform': 'sine',
    'bass_harmonics': (1.0, 0.18, 0.03),
    'bass_amplitude': 0.16,
    'drums': 'none',
    'drum_amplitude': 0.0,
    'melody_density': 0.30,
    'melody_rests': 0.54,
    'melody_lift': 0.2,
    'swing': 0.0,
    'phrase_bars': 8,
    'low_pass_hz': 2600.0,
    'delay_seconds': 0.74,
    'delay_feedback': 0.38,
    'delay_mix': 0.42,
    'min_seconds': float(config.GAMEPLAY_MUSIC_MIN_SECONDS),
    'seed': 431609,
}

#: Open crossing: 74 BPM, G major pentatonic over ninths and suspensions that
#: never quite land, a slow arpeggio under the lead, and no drums.  The floatiest
#: of the four - the one for the long walk between two things the player has
#: already decided to walk between.
GAMEPLAY_DRIFT_SPEC = {
    'name': 'music_drift',
    'tempo_bpm': float(config.GAMEPLAY_DRIFT_BPM),
    'key_midi': 55,
    'scale': 'major_pentatonic',
    # The idea is unchanged and the spelling had to be.  This track wanted chords
    # that never quite resolve, and a major seventh on the tonic does exactly that
    # - at the cost of an F sharp sitting a semitone under the G the tune keeps
    # returning to, and a major on the fourth did the same trick to the C.  An
    # added ninth leaves a chord unresolved in a better way: with no third at all
    # it declines to say major or minor, so the loop can go round forever without
    # sounding finished, and there is nothing in it for the melody to clash with.
    # A perfect cadence every eight bars would have the player waiting for an
    # ending instead of looking at the trees.
    'progression': (('add9', 0), ('sus2', 7), ('min7', 9), ('maj', 0),
                    ('add9', 0), ('min7', 9), ('sus2', 2), ('sus4', 7)),
    'chord_octave': 0,
    'lead_octave': 12,
    'bass_octave': -12,
    'bass_pattern': 'root_fifth',
    'lead_waveform': 'sine',
    'lead_harmonics': (1.0, 0.12, 0.02),
    'lead_amplitude': 0.20,
    'lead_vibrato_rate': 3.0,
    'lead_vibrato_depth': 0.35,
    'accompaniment': 'arpeggio',
    'accompaniment_waveform': 'organ',
    'accompaniment_harmonics': (1.0, 0.24, 0.06),
    'accompaniment_amplitude': 0.085,
    'counter': 'bell',
    'counter_octave': 12,
    'counter_waveform': 'bell',
    'counter_harmonics': (1.0,),
    'counter_amplitude': 0.04,
    'bass_waveform': 'sine',
    'bass_harmonics': (1.0, 0.2, 0.04),
    'bass_amplitude': 0.15,
    'drums': 'none',
    'drum_amplitude': 0.0,
    'melody_density': 0.38,
    'melody_rests': 0.48,
    'melody_lift': 0.3,
    'swing': 0.0,
    'phrase_bars': 4,
    'low_pass_hz': 3100.0,
    'delay_seconds': 0.66,
    'delay_feedback': 0.36,
    'delay_mix': 0.40,
    'min_seconds': float(config.GAMEPLAY_MUSIC_MIN_SECONDS),
    'seed': 605183,
}

#: Music theme name -> (arrangement, config file constant).
MUSIC_TRACKS = {
    'main_theme': (MAIN_THEME_SPEC, config.MAIN_THEME_FILE),
    'gameplay': (GAMEPLAY_MUSIC_SPEC, config.GAMEPLAY_MUSIC_FILE),
    'gameplay_shallows': (GAMEPLAY_SHALLOWS_SPEC, config.GAMEPLAY_SHALLOWS_FILE),
    'gameplay_hollow': (GAMEPLAY_HOLLOW_SPEC, config.GAMEPLAY_HOLLOW_FILE),
    'gameplay_drift': (GAMEPLAY_DRIFT_SPEC, config.GAMEPLAY_DRIFT_FILE),
}

#: The exploration loops an island may pick between.  The menu theme is
#: deliberately not in here: it belongs to the menus and to the victory card, and
#: it is far too cheerful to spend forty minutes walking through a wood to.
GAMEPLAY_SONGS = tuple(name for name in MUSIC_TRACKS if name != 'main_theme')


# ---------------------------------------------------------------------------
# Short sound effects
# ---------------------------------------------------------------------------
#: Recipe for every effect the game plays. ``kind`` selects the builder inside
#: :func:`generate_sfx`; every other key is a builder parameter.
SFX_SPECS = {
    'hover': {'kind': 'blip', 'duration': 0.085, 'start_hz': 1180.0,
              'end_hz': 1620.0, 'amplitude': 0.20},
    'click': {'kind': 'click', 'duration': 0.135, 'start_hz': 880.0,
              'end_hz': 210.0, 'amplitude': 0.30, 'tick_hz': 4200.0},
    'happy_alert': {'kind': 'arpeggio', 'duration': 0.80,
                    'notes': (76, 81, 83, 88), 'waveform': 'bell',
                    'amplitude': 0.30, 'step_seconds': 0.085},
    'fanfare': {'kind': 'fanfare', 'duration': 2.75,
                'melody': ((74, 0.14), (76, 0.14), (78, 0.14), (81, 0.42),
                           (79, 0.14), (81, 0.14), (83, 0.62), (86, 0.9)),
                'amplitude': 0.30},
    'splash': {'kind': 'splash', 'duration': 0.75, 'amplitude': 0.26},
    'rustle': {'kind': 'rustle', 'duration': 0.55, 'amplitude': 0.20},
    # A ship's horn: a low fundamental swelled into a fifth above it, both with
    # enough upper partials to cut through the music. Long enough to feel like a
    # proper send-off, short enough not to sit on top of the crossing.
    'sail': {'kind': 'horn', 'duration': 1.5, 'amplitude': 0.30, 'root': 45,
             'interval': ((0, 1.0), (7, 0.62), (12, 0.34)), 'attack': 0.16},
    # Two falling notes with no vibrato and no warmth: the sound of something
    # saying no, used when the vessel refuses to start without the last creature.
    'deny': {'kind': 'buzz', 'duration': 0.42, 'amplitude': 0.24,
             'notes': (62, 55), 'step_seconds': 0.15},
}

#: Effect name -> the WAV file it is cached in (see :mod:`config`).
SFX_FILES = {
    'hover': config.SFX_HOVER_FILE,
    'click': config.SFX_CLICK_FILE,
    'happy_alert': config.SFX_HAPPY_ALERT_FILE,
    'fanfare': config.SFX_FANFARE_FILE,
    'splash': config.SFX_SPLASH_FILE,
    'rustle': config.SFX_RUSTLE_FILE,
    'sail': config.SFX_SAIL_FILE,
    'deny': config.SFX_DENY_FILE,
}


def generate_sfx(name: str) -> np.ndarray:
    """
    Render one short sound effect by name.

    =========  ======================================================
    ``hover``  rising sine blip, quiet enough to sit under the music
    ``click``  falling sweep plus a noise transient: a soft "tick"
    ``happy_alert``  bright four note bell arpeggio (creature found)
    ``fanfare``  trumpeted triad run ending on a held major chord
    ``splash``  high-passed noise with a descending watery sweep
    ``rustle``  band-passed, wobbling noise (leaves / foliage)
    ``sail``  swelled organ chord a fifth apart: the vessel's departure horn
    ``deny``  two flat falling square notes: something refusing to start
    =========  ======================================================

    @param name: Effect key of :data:`SFX_SPECS`
    @returns Mono float buffer, edge-faded and normalised
    @raises KeyError: When *name* is not a known effect
    """
    if name not in SFX_SPECS:
        raise KeyError("Unknown sound effect %r (have: %s)"
                       % (name, ", ".join(sorted(SFX_SPECS))))
    spec = SFX_SPECS[name]
    kind = spec['kind']
    duration = float(spec.get('duration', 0.2))
    amplitude = float(spec.get('amplitude', 0.25))
    total = int(round(duration * SAMPLE_RATE))
    buffer = np.zeros(total, dtype=np.float64)

    if kind == 'blip':
        mix_at(buffer, render_sweep(duration * 0.92, spec['start_hz'],
                                    spec['end_hz'], amplitude=amplitude,
                                    curve=0.7, harmonic=0.18), 0)
    elif kind == 'click':
        mix_at(buffer, render_sweep(duration * 0.85, spec['start_hz'],
                                    spec['end_hz'], amplitude=amplitude,
                                    curve=1.4, harmonic=0.35), 0)
        mix_at(buffer, render_noise_burst(0.035, amplitude=amplitude * 0.75,
                                          decay=90.0, cutoff_hz=spec['tick_hz'],
                                          high_pass_hz=1400.0, seed=11), 0)
    elif kind == 'arpeggio':
        step = float(spec.get('step_seconds', 0.09))
        for index, midi_note in enumerate(spec['notes']):
            start = int(round(index * step * SAMPLE_RATE))
            length = duration - (start / float(SAMPLE_RATE))
            if length <= 0.02:
                continue
            mix_at(buffer, render_note(int(midi_note), length,
                                       waveform=spec.get('waveform', 'bell'),
                                       harmonics=(1.0, 0.45, 0.25, 0.1),
                                       amplitude=amplitude,
                                       attack=0.006, decay=0.3, sustain=0.25,
                                       release=0.55), start)
    elif kind == 'fanfare':
        cursor_sample = 0
        for midi_note, length in spec['melody']:
            note_seconds = max(0.06, float(length))
            if cursor_sample + int(note_seconds * SAMPLE_RATE) > total:
                break
            mix_at(buffer, render_note(int(midi_note), note_seconds * 0.94,
                                       waveform='organ',
                                       harmonics=(1.0, 0.55, 0.30, 0.16),
                                       amplitude=amplitude,
                                       attack=0.01, decay=0.18, sustain=0.72,
                                       release=0.22), cursor_sample)
            mix_at(buffer, render_note(int(midi_note) - 12, note_seconds * 0.94,
                                       waveform='triangle',
                                       harmonics=(1.0, 0.4),
                                       amplitude=amplitude * 0.55,
                                       attack=0.012, decay=0.2, sustain=0.7,
                                       release=0.25), cursor_sample)
            cursor_sample += int(round(note_seconds * SAMPLE_RATE))
        final_start = max(0, total - int(round(0.85 * SAMPLE_RATE)))
        chord = build_chord(74, 'maj') + [74 + 12, 74 - 12]
        pad_seconds = (total - final_start) / float(SAMPLE_RATE)
        mix_at(buffer, render_pad(chord, pad_seconds,
                                  amplitude=amplitude * 0.9,
                                  waveform='organ'), final_start)
    elif kind == 'splash':
        times = time_axis(duration)
        noise = render_noise_burst(duration, amplitude=amplitude, decay=4.5,
                                   cutoff_hz=6500.0, high_pass_hz=420.0, seed=23)
        wobble = 1.0 + 0.35 * np.sin(2.0 * math.pi * 6.5 * times) \
            * np.exp(-2.5 * times / max(0.05, duration))
        reached = min(buffer.size, noise.size, wobble.size)
        buffer[:reached] = (noise * wobble)[:reached]
        mix_at(buffer, render_sweep(duration * 0.6, 620.0, 180.0,
                                    amplitude=amplitude * 0.35, curve=1.2), 0)
    elif kind == 'horn':
        # A ship's horn is a chord, not a note: the fundamental, the fifth above
        # it and a thin octave on top, all breathing in together. The slow attack
        # is what sells it - a horn does not arrive, it swells.
        attack = float(spec.get('attack', 0.15))
        for offset, share in spec['interval']:
            mix_at(buffer, render_note(int(spec['root']) + int(offset),
                                       duration * 0.94, waveform='organ',
                                       harmonics=(1.0, 0.52, 0.34, 0.2, 0.1),
                                       amplitude=amplitude * float(share),
                                       attack=attack, decay=0.1, sustain=0.88,
                                       release=0.3, vibrato_rate=5.2,
                                       vibrato_depth=0.0035), 0)
        mix_at(buffer, render_noise_burst(duration * 0.5,
                                          amplitude=amplitude * 0.06,
                                          decay=2.2, cutoff_hz=900.0,
                                          high_pass_hz=180.0, seed=61), 0)
    elif kind == 'buzz':
        # Two flat descending notes: deliberately airless, so the refusal reads
        # as a refusal even before the player has read the message.
        step = float(spec.get('step_seconds', 0.14))
        for index, midi_note in enumerate(spec['notes']):
            start = int(round(index * step * SAMPLE_RATE))
            length = max(0.05, duration - (start / float(SAMPLE_RATE)))
            mix_at(buffer, render_note(int(midi_note), length,
                                       waveform='square',
                                       harmonics=(1.0, 0.0, 0.4, 0.0, 0.18),
                                       amplitude=amplitude,
                                       attack=0.005, decay=0.06, sustain=0.72,
                                       release=0.1), start)
    else:  # 'rustle'
        burst = render_noise_burst(duration, amplitude=amplitude, decay=3.2,
                                   cutoff_hz=2600.0, high_pass_hz=700.0, seed=41)
        times = time_axis(duration)
        flutter = 0.55 + 0.45 * np.abs(np.sin(2.0 * math.pi * 7.3 * times))
        reached = min(buffer.size, burst.size, flutter.size)
        buffer[:reached] = (burst * flutter)[:reached]

    buffer = low_pass(buffer, 8000.0, order=2)
    return edge_fade(normalize(buffer, amplitude), 6.0)


# ---------------------------------------------------------------------------
# WAV file output helpers
# ---------------------------------------------------------------------------
def samples_to_int16(samples: np.ndarray) -> np.ndarray:
    """
    Clip a float buffer into little-endian 16 bit PCM.

    @param samples: Float buffer nominally in ``-1..1``
    @returns :class:`numpy.ndarray` of ``int16`` samples
    """
    clipped = np.clip(np.asarray(samples, dtype=np.float64), -1.0, 1.0)
    return (clipped * 32767.0).astype('<i2')


def write_wav(path: str, samples: np.ndarray, sample_rate: int = None) -> str:
    """
    Write a mono 16 bit PCM WAV file, creating parent folders when needed.

    The file is written to a ``.part`` sibling first and then moved into place,
    so a crash mid-render can never leave a truncated WAV that the game would
    happily try to load.

    @param path: Destination path (absolute or project relative)
    @param samples: Float buffer to write
    @param sample_rate: Sample rate, defaults to :data:`SAMPLE_RATE`
    @returns Absolute path of the file that was written
    @raises OSError: When the file cannot be created or written
    """
    absolute = config.asset_path(path)
    config.ensure_directory(os.path.dirname(absolute))
    rate = int(sample_rate or SAMPLE_RATE)
    frames = samples_to_int16(samples)
    temp_path = absolute + '.part'
    with wave.open(temp_path, 'wb') as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(frames.tobytes())
    os.replace(temp_path, absolute)
    _logger.info("Wrote %s (%.2f s, %d bytes)", absolute,
                 frames.size / float(rate), os.path.getsize(absolute))
    return absolute


def music_fingerprint(theme_name: str) -> str:
    """
    Fingerprint of the arrangement a music track is rendered from.

    The rendered WAV is a cache, and any cache has to know when it went stale.
    Comparing file dates would do it roughly, but the arrangement is the thing
    that actually decides the sound, so the arrangement is what gets hashed: an
    edited tempo, a new voice or a different chord is a different fingerprint,
    and the next launch re-renders instead of replaying yesterday's music.

    @param theme_name: Key of :data:`MUSIC_TRACKS`
    @returns Short hexadecimal digest of the arrangement
    @raises KeyError: When the theme name is unknown
    """
    spec, _relative = MUSIC_TRACKS[theme_name]
    digest = hashlib.sha1()
    for key in sorted(spec):
        digest.update(("%s=%r;" % (key, spec[key])).encode("utf-8"))
    return digest.hexdigest()[:12]


def _stamp_table() -> dict:
    """
    Read the ``{theme: fingerprint}`` table of the audio already on disk.

    @returns Dict of recorded fingerprints, empty when nothing is recorded
    """
    try:
        with open(config.asset_path(config.MUSIC_STAMPS_FILE)) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return dict(data) if isinstance(data, dict) else {}


def _record_stamp(theme_name: str, fingerprint: str) -> None:
    """
    Note that the WAV of *theme_name* on disk was rendered from *fingerprint*.

    Failing to write the note only costs a re-render at the next launch, so this
    never raises and never interrupts the render that just succeeded.

    @param theme_name: Key of :data:`MUSIC_TRACKS`
    @param fingerprint: Value returned by :func:`music_fingerprint`
    """
    table = _stamp_table()
    table[str(theme_name)] = str(fingerprint)
    try:
        with open(config.asset_path(config.MUSIC_STAMPS_FILE), "w") as handle:
            json.dump(table, handle, indent=1, sort_keys=True)
    except OSError as exc:
        _logger.warning("Could not record the music stamp (%s)", exc)


def ensure_music(theme_name: str, force: bool = False) -> str:
    """
    Return the WAV path of a music track, rendering it when missing or stale.

    A cached track is kept only while it was rendered from the arrangement now
    in :data:`MUSIC_TRACKS`; re-rendering an unchanged arrangement would burn
    CPU to write identical bytes, and re-rendering a changed one is exactly what
    makes an edit to the music reach the player.

    @param theme_name: Key of :data:`MUSIC_TRACKS`
    @param force: Re-render even when the file already exists and is current
    @returns Absolute path of a usable WAV file
    """
    spec, relative = MUSIC_TRACKS[theme_name]
    absolute = config.asset_path(relative)
    fingerprint = music_fingerprint(theme_name)
    shortest = float(spec['min_seconds']) * 0.9 * SAMPLE_RATE * 2
    if not force and os.path.isfile(absolute) and os.path.getsize(absolute) > shortest:
        if _stamp_table().get(str(theme_name)) == fingerprint:
            return absolute
        _logger.info("Arrangement of %s changed; re-rendering %s",
                     theme_name, absolute)
    write_wav(absolute, generate_melodic_sequence(spec))
    _record_stamp(theme_name, fingerprint)
    return absolute


def ensure_sfx(name: str, force: bool = False) -> str:
    """
    Return the WAV path of an effect, rendering it when missing.

    @param name: Key of :data:`SFX_SPECS`
    @param force: Re-render even when the file already exists
    @returns Absolute path of a usable WAV file
    """
    if name not in SFX_FILES:
        raise KeyError("Unknown sound effect %r (have: %s)"
                       % (name, ", ".join(sorted(SFX_FILES))))
    absolute = config.asset_path(SFX_FILES[name])
    if not force and os.path.isfile(absolute) and os.path.getsize(absolute) > 44:
        return absolute
    return write_wav(absolute, generate_sfx(name))


def generate_all(force: bool = False) -> dict:
    """
    Render every music track and effect into ``assets/audio``.

    @param force: Re-render files that already exist
    @returns ``{name: absolute path}`` of everything produced
    """
    produced = {}
    for theme_name in MUSIC_TRACKS:
        produced[theme_name] = ensure_music(theme_name, force=force)
    for effect_name in SFX_FILES:
        produced[effect_name] = ensure_sfx(effect_name, force=force)
    return produced


def wav_duration_seconds(path: str) -> float:
    """
    Read the length of a WAV file straight from its header.

    Used by the test-suite (and the options screen debug line) to prove the
    generated loops clear the 60 s requirement without decoding audio.

    @param path: Absolute or project relative path of a WAV file
    @returns Duration in seconds (0.0 when the file is missing or unreadable)
    """
    absolute = config.asset_path(path)
    try:
        with wave.open(absolute, 'rb') as handle:
            frames = handle.getnframes()
            rate = handle.getframerate() or 1
            return frames / float(rate)
    except (OSError, ValueError) as exc:
        _logger.warning("Could not read WAV header of %s (%s)", absolute, exc)
        return 0.0


class SoundManager(object):
    """
    Mixer owner: streams music on a loop, plays effects on free channels.

    Every public method is safe to call when audio is unavailable - the manager
    simply logs the attempt once and returns False, which is what keeps the
    game running on machines without an output device (and lets the headless
    test-suite exercise the whole code path).

    @ivar available: True when the mixer initialised and effects can play
    """

    #: How many simultaneous effects the mixer may mix.
    CHANNEL_COUNT = 12

    def __init__(self, settings=None, preload: bool = False):
        """
        Create the manager and try to bring the mixer up.

        @param settings: Optional :class:`settings.GameSettings` (or dict with
            ``music_volume`` / ``sfx_volume`` / ``muted`` keys)
        @param preload: Render/load every asset during construction
        """
        self.settings = settings
        self.available = False
        self.music_theme = None
        self.music_file = None
        self._sfx_cache = {}
        self._missing_reported = set()
        self.music_volume = self._read_setting('music_volume',
                                               config.DEFAULT_MUSIC_VOLUME)
        self.sfx_volume = self._read_setting('sfx_volume',
                                             config.DEFAULT_SFX_VOLUME)
        self.muted = bool(self._read_setting('muted', False))
        self.initialize()
        if preload:
            self.preload()

    # -- setup ----------------------------------------------------------------
    def _read_setting(self, key: str, default):
        """
        Read one audio-related setting from whatever settings object was given.

        @param key: Setting name
        @param default: Value used when the setting is absent
        @returns The stored value or *default*
        """
        if self.settings is None:
            return default
        if isinstance(self.settings, dict):
            return self.settings.get(key, default)
        live = getattr(self.settings, 'live', None)
        if isinstance(live, dict) and key in live:
            return live[key]
        getter = getattr(self.settings, 'get', None)
        if callable(getter):
            return getter(key, default)
        return getattr(self.settings, key, default)

    def initialize(self) -> bool:
        """
        Start the mixer with the parameters from :mod:`config`.

        @returns True when the mixer is usable
        """
        if self.available:
            return True
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=SAMPLE_RATE, size=-config.AUDIO_BIT_DEPTH,
                                  channels=max(1, config.AUDIO_CHANNELS),
                                  buffer=config.AUDIO_BUFFER_SIZE)
            pygame.mixer.set_num_channels(self.CHANNEL_COUNT)
            pygame.mixer.set_reserved(0)
            self.available = True
            _logger.info("Audio mixer online: %s", (pygame.mixer.get_init(),))
            self.apply_volumes()
        except pygame.error as exc:
            self.available = False
            _logger.warning("Audio unavailable (%s); running silently", exc)
        return self.available

    def preload(self, force: bool = False) -> dict:
        """
        Render every missing WAV asset and cache the short effects.

        Music is deliberately *not* loaded into RAM: it is streamed from disk
        by ``pygame.mixer.music`` so a 70 second track costs nothing.

        @param force: Re-render assets that already exist on disk
        @returns ``{name: path}`` of the assets that are ready to use
        """
        ready = {}
        for effect_name in SFX_FILES:
            try:
                path = ensure_sfx(effect_name, force=force)
                if self.available:
                    self._sfx_cache[effect_name] = pygame.mixer.Sound(path)
                ready[effect_name] = path
            except FileNotFoundError as exc:
                _logger.error("Effect asset %s missing and could not be "
                              "generated: %s", effect_name, exc)
            except pygame.error as exc:
                _logger.error("Could not load effect %s (%s)", effect_name, exc)
        for theme_name in MUSIC_TRACKS:
            try:
                ready[theme_name] = ensure_music(theme_name, force=force)
            except OSError as exc:
                _logger.error("Could not prepare music %s (%s)", theme_name, exc)
        self.apply_volumes()
        return ready

    # -- volumes --------------------------------------------------------------
    @property
    def effective_music_volume(self) -> float:
        """Music level actually sent to the mixer (0 when muted)."""
        return 0.0 if self.muted else max(0.0, min(1.0, float(self.music_volume)))

    @property
    def effective_sfx_volume(self) -> float:
        """Effect level actually sent to the mixer (0 when muted)."""
        return 0.0 if self.muted else max(0.0, min(1.0, float(self.sfx_volume)))


    def apply_volumes(self) -> None:
        """Push the stored volumes into the pygame mixer (no-op when off)."""
        if not self.available:
            return
        try:
            pygame.mixer.music.set_volume(self.effective_music_volume)
            for sound in self._sfx_cache.values():
                sound.set_volume(self.effective_sfx_volume)
        except pygame.error as exc:  # pragma: no cover - mixer race guard
            _logger.warning("Could not apply volumes (%s)", exc)

    def sync_from_settings(self, settings=None) -> None:
        """
        Re-read volumes from the settings object (call after options apply).

        @param settings: Replacement settings object, usually unchanged
        """
        if settings is not None:
            self.settings = settings
        self.music_volume = self._read_setting('music_volume', self.music_volume)
        self.sfx_volume = self._read_setting('sfx_volume', self.sfx_volume)
        self.muted = bool(self._read_setting('muted', self.muted))
        self.apply_volumes()

    # -- effects ---------------------------------------------------------------
    def sound(self, name: str):
        """
        Fetch one cached effect, rendering and loading it on first use.

        @param name: Key of :data:`SFX_FILES`
        @returns :class:`pygame.mixer.Sound`, or None when audio is off or the
            asset could not be produced
        """
        if not self.available:
            return None
        if name in self._sfx_cache:
            return self._sfx_cache[name]
        reason = None
        try:
            sound = pygame.mixer.Sound(ensure_sfx(name))
        except FileNotFoundError as exc:
            reason = "missing (%s)" % exc
        except pygame.error as exc:
            reason = "unreadable (%s)" % exc
        else:
            sound.set_volume(self.effective_sfx_volume)
            self._sfx_cache[name] = sound
            return sound
        if name not in self._missing_reported:
            self._missing_reported.add(name)
            _logger.error("Effect %s is %s and cannot be played", name, reason)
        return None

    def play_sfx(self, name: str, volume: float = None) -> bool:
        """
        Play an effect on the next free mixer channel.

        @param name: Key of :data:`SFX_FILES`
        @param volume: One-off volume multiplier (used to soften hover blips)
        @returns True when the effect was started
        """
        sound = self.sound(name)
        if sound is None:
            return False
        try:
            channel = sound.play()
            if channel is None:
                channel = pygame.mixer.find_channel(True)
                if channel is None:
                    return False
                channel.play(sound)
            if volume is not None:
                scale = max(0.0, min(1.0, float(volume)))
                channel.set_volume(self.effective_sfx_volume * scale)
            return True
        except pygame.error as exc:
            _logger.warning("Could not play effect %s (%s)", name, exc)
            return False

    # -- music ------------------------------------------------------------------
    def play_music(self, theme_name: str, fade_ms: int = 900,
                   restart: bool = False) -> bool:
        """
        Stream one of the soundtracks on an endless loop.

        @param theme_name: Key of :data:`MUSIC_TRACKS` - ``"main_theme"`` for the
            menus, or one of :data:`GAMEPLAY_SONGS` for the forest
        @param fade_ms: Cross-fade length in milliseconds
        @param restart: Replay from the start even if already playing
        @returns True when the track is playing
        """
        if not self.available:
            return False
        if self.music_theme == theme_name and not restart and self.is_music_playing():
            return True
        try:
            path = ensure_music(theme_name)
        except FileNotFoundError as exc:
            _logger.error("Music %s could not be generated: %s", theme_name, exc)
            return False
        except OSError as exc:
            _logger.error("Music %s could not be written: %s", theme_name, exc)
            return False
        try:
            if fade_ms > 0 and self.is_music_playing():
                pygame.mixer.music.fadeout(fade_ms)
            pygame.mixer.music.load(path)
            try:
                pygame.mixer.music.play(loops=-1, fade_ms=max(0, int(fade_ms)))
            except TypeError:  # pragma: no cover - older pygame builds
                pygame.mixer.music.play(loops=-1)
                pygame.mixer.music.set_volume(0.0)
                pygame.mixer.music.set_volume(self.effective_music_volume)
            pygame.mixer.music.set_volume(self.effective_music_volume)
        except pygame.error as exc:
            _logger.error("Could not start music %s (%s)", theme_name, exc)
            return False
        self.music_theme = theme_name
        self.music_file = path
        _logger.info("Music playing: %s (%.1f s loop)", theme_name,
                     wav_duration_seconds(path))
        return True

    def stop_music(self, fade_ms: int = 350) -> None:
        """
        Stop the current soundtrack with a short fade.

        @param fade_ms: Fade length in milliseconds
        """
        if not self.available:
            return
        try:
            if fade_ms > 0 and self.is_music_playing():
                pygame.mixer.music.fadeout(fade_ms)
            else:
                pygame.mixer.music.stop()
        except pygame.error as exc:
            _logger.warning("Could not stop music (%s)", exc)
        self.music_theme = None

    def pause_music(self) -> None:
        """Pause playback (used while the game is paused)."""
        if not self.available:
            return
        try:
            pygame.mixer.music.pause()
        except pygame.error as exc:  # pragma: no cover - defensive
            _logger.debug("Music pause failed (%s)", exc)

    def resume_music(self) -> None:
        """Resume a paused soundtrack."""
        if not self.available:
            return
        try:
            pygame.mixer.music.unpause()
        except pygame.error as exc:  # pragma: no cover - defensive
            _logger.debug("Music resume failed (%s)", exc)

    def is_music_playing(self) -> bool:
        """
        Report whether the mixer is currently playing a soundtrack.

        @returns True when music is audible or paused mid-stream
        """
        if not self.available:
            return False
        try:
            return bool(pygame.mixer.music.get_busy())
        except pygame.error:
            return False

    def current_theme(self):
        """
        Name of the soundtrack last handed to the mixer.

        @returns Theme name, or None when nothing has been started
        """
        return self.music_theme

    # -- teardown ----------------------------------------------------------------
    def shutdown(self) -> None:
        """Stop everything and quit the mixer (called on game exit)."""
        if not self.available:
            return
        try:
            pygame.mixer.music.stop()
            pygame.mixer.stop()
            pygame.mixer.quit()
        except pygame.error as exc:  # pragma: no cover - exiting cleanly
            _logger.debug("Mixer shutdown reported %s", exc)
        self._sfx_cache.clear()
        self.available = False
        self.music_theme = None

    def status(self) -> dict:
        """
        Snapshot of the audio state, handy for logging and debug overlays.

        @returns Dictionary describing availability, volumes and the length of
            each rendered music loop
        """
        loops = {}
        for theme_name, (_, relative) in MUSIC_TRACKS.items():
            path = config.asset_path(relative)
            loops[theme_name] = round(wav_duration_seconds(path), 2) \
                if os.path.isfile(path) else 0.0
        return {
            'available': self.available,
            'muted': self.muted,
            'music_volume': self.music_volume,
            'sfx_volume': self.sfx_volume,
            'theme': self.music_theme,
            'loop_seconds': loops,
            'cached_effects': sorted(self._sfx_cache),
        }
