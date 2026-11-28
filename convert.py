"""Turns a piano recording (MP3, WAV, FLAC, OGG) into notes for Piano Practice.

Run with the converter environment's Python:
    converter-env\\Scripts\\python.exe convert.py <audio file> <output folder>

Writes into the output folder:
    notes.json  every note the model heard, each with a 0-1 score for how likely it is to be a real note
                (the app's clean-up slider hides the doubtful ones), plus pedal and the recommended cut-off
    result.mid  the notes at the recommended cut-off, as a right-hand and a left-hand track

Prints "PROGRESS <0-100>" lines while working so the app can show a progress bar.

Why scores: the model hears overtones, echoes and other instruments too, and some of those cross its
yes/no line as "extra" notes. Each candidate note is checked for warning signs (see warning_signs) and a
filter fitted on recordings with known notes turns those into the score (cleanup.joblib, next to the model).
"""
import json
import os
import sys

import mido
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, 'converter-env', 'model', 'piano_transcription.pth')
FILTER = os.path.join(HERE, 'converter-env', 'model', 'cleanup.joblib')
SAMPLE_RATE = 16000          # what the model expects
FPS, LOWEST = 100, 21        # model output: 100 frames a second, 88 keys from A0
CANDIDATE_ONSET = 0.1        # cast a wide net; the score decides what is kept
HARMONICS = [12, 19, 24, 28, 31]   # overtones above a real note: octave, octave+5th, 2 octaves, ...
TICKS = 480                  # ticks per beat; with 120 bpm one beat = 0.5 s
SEC_TO_TICKS = TICKS * 2
SIGNS = ['peak', 'vel', 'fmean', 'dur', 'peak_rel', 'vel_rel', 'harm_peak', 'harm_ratio',
         'nb_peak', 'gap', 'prev_active', 'pre_frame', 'loud_rel', 'pitch', 'density', 'prev_peak', 'prev_vel_rel',
         'key_fit', 'same_key', 'sync', 'sharp', 'harm_frame', 'next_gap']


def progress(pct):
    print('PROGRESS', int(pct), flush=True)


def candidates(od):
    """All notes the model might have heard: rows of (onset s, offset s, key, velocity 0-1), and pedal."""
    from piano_transcription_inference.utilities import RegressionPostProcessor
    pp = RegressionPostProcessor(FPS, 88, CANDIDATE_ONSET, 0.3, 0.1, 0.2)
    notes, pedal = pp.output_dict_to_note_pedal_arrays(dict(od))
    notes = np.zeros((0, 4), np.float32) if len(notes) == 0 else notes[np.argsort(notes[:, 0], kind='stable')]
    return notes, (pedal if pedal is not None and len(pedal) else np.zeros((0, 2)))


def warning_signs(od, c):
    """Measurements that tell real notes from extras, one row per candidate, columns in SIGNS order."""
    on, off, p, vel = c[:, 0], c[:, 1], c[:, 2].astype(int), c[:, 3]
    ro, fr = od['reg_onset_output'], od['frame_output']
    T = ro.shape[0]
    k = p - LOWEST
    f = np.clip(np.round(on * FPS).astype(int), 1, T - 2)
    peak = np.maximum.reduce([ro[f - 1, k], ro[f, k], ro[f + 1, k]])        # model's confidence a key was struck
    fe = np.clip(np.round(off * FPS).astype(int), f + 1, T)
    S = {name: np.zeros(len(on)) for name in SIGNS}
    S['peak'], S['vel'] = peak, vel
    S['fmean'] = np.array([fr[a:min(b, a + 50), kk].mean() for a, b, kk in zip(f, fe, k)])
    S['pre_frame'] = fr[np.clip(f - 4, 0, None), k]                         # was the key already sounding?
    S['dur'] = np.log(off - on + 0.02)
    S['pitch'] = (p - 60) / 24
    S['sharp'] = peak - (ro[np.clip(f - 6, 0, None), k] + ro[np.clip(f + 6, None, T - 1), k]) / 2   # a clean strike, not a smear
    hk = np.stack([np.where(k - h >= 0, fr[f, np.clip(k - h, 0, None)], 0) for h in HARMONICS])
    S['harm_frame'] = hk.max(axis=0)                                        # a lower key sounding whose overtone this is
    # the song as a whole: which notes of the scale it uses, and which keys it keeps coming back to
    sure = peak > 0.6
    scale = np.bincount(p[sure] % 12, minlength=12) / max(sure.sum(), 1)
    S['key_fit'] = scale[p % 12]
    S['same_key'] = np.log1p(np.bincount(p[sure], minlength=128)[p] - sure)
    sure_on, sure_p = on[sure], p[sure]
    nxt = {}
    for i in range(len(on) - 1, -1, -1):                                    # time until the same key is struck again
        S['next_gap'][i] = min(nxt[p[i]] - on[i], 3) if p[i] in nxt else 3
        nxt[p[i]] = on[i]
    last_same = {}
    for i in range(len(on)):
        other = np.abs(sure_on[sure_p != p[i]] - on[i])                     # real notes mostly land together with
        S['sync'][i] = min(other.min(), 0.25) if len(other) else 0.25       # other notes; echoes land anywhere
        near = np.abs(on - on[i]) < 0.05                                    # struck at the same moment
        S['peak_rel'][i] = peak[i] - peak[near].max()
        S['vel_rel'][i] = vel[i] - vel[near].max()
        S['density'][i] = near.sum()
        close = np.abs(on - on[i]) < 0.06
        h = close & np.isin(p[i] - p, HARMONICS)                            # a note below whose overtone this could be
        S['harm_peak'][i] = peak[h].max() if h.any() else 0
        S['harm_ratio'][i] = peak[i] / peak[h].max() if h.any() else 2
        nb = close & (np.abs(p - p[i]) == 1)                                # smear from the key next door
        S['nb_peak'][i] = peak[nb].max() if nb.any() else 0
        j = last_same.get(p[i])                                             # echo of the same key re-triggering
        S['gap'][i] = min(on[i] - on[j], 3) if j is not None else 3
        S['prev_active'][i] = float(j is not None and off[j] > on[i] - 0.03)
        if j is not None and on[i] - on[j] < 3:                             # a real re-strike is about as firm
            S['prev_peak'][i] = peak[j]                                     # as the strike before it; an echo
            S['prev_vel_rel'][i] = vel[i] - vel[j]                          # is a faint copy
        last_same[p[i]] = i
        loud = np.abs(on - on[i]) < 1.5
        S['loud_rel'][i] = vel[i] - vel[loud].max()                        # quiet compared with the music around it
    return np.stack([S[name] for name in SIGNS], axis=1)


def realness(X):
    """0-1 score per candidate, and the recommended cut-off. If the fitted filter is missing or was made
    for different warning signs, fall back to the model's own confidence with its usual 0.3 cut-off."""
    try:
        import joblib
        m = joblib.load(FILTER)
        if m['signs'] == SIGNS:
            return m['model'].predict_proba(X)[:, 1], m['threshold']
    except Exception:
        pass
    return X[:, SIGNS.index('peak')], 0.3


def split_hands(c, keep):
    """True for left-hand notes. Within each few seconds the split sits halfway between the lowest and
    highest kept notes, held near the middle of the keyboard, so stray extras can't drag it around."""
    on, p = c[:, 0], c[:, 2]
    kon, kp = on[keep], p[keep]
    lo, hi = np.searchsorted(kon, on - 3.0), np.searchsorted(kon, on + 3.0)
    left = np.zeros(len(on), bool)
    for i in range(len(on)):
        nearby = kp[lo[i]:hi[i]]
        split = min(max((nearby.min() + nearby.max()) / 2, 52), 67) if len(nearby) else 60
        left[i] = p[i] < split
    return left


def track(name, notes, pedals=()):
    events = []   # (seconds, order, message) - note-offs sort before note-ons at the same time
    for on, off, key, vel in notes:
        events.append((on, 1, mido.Message('note_on', note=int(key), velocity=int(vel))))
        events.append((max(off, on + 0.03), 0, mido.Message('note_off', note=int(key), velocity=0)))
    for on, off in pedals:
        events.append((on, 1, mido.Message('control_change', control=64, value=127)))
        events.append((off, 0, mido.Message('control_change', control=64, value=0)))
    events.sort(key=lambda e: (e[0], e[1]))
    t = mido.MidiTrack([mido.MetaMessage('track_name', name=name)])
    last = 0
    for sec, _, msg in events:
        tick = int(round(sec * SEC_TO_TICKS))
        t.append(msg.copy(time=tick - last))
        last = tick
    return t


def main(src, out_dir):
    progress(1)
    # heavy imports after the first progress line so the app shows something straight away
    import soundfile
    import soxr
    from piano_transcription_inference import PianoTranscription
    from piano_transcription_inference.pytorch_utils import forward
    import librosa
    try:
        original, rate = soundfile.read(src, dtype='float32', always_2d=True)
    except Exception:
        raise SystemExit('ERROR This audio file could not be read. Try converting it to MP3 or WAV first.')
    original = original.mean(axis=1)
    audio = soxr.resample(original, rate, SAMPLE_RATE)
    if len(audio) < SAMPLE_RATE:
        raise SystemExit('ERROR The recording is too short or could not be read.')
    # Recordings tuned between the keys (slowed/sped-up versions, A=432 pianos) make the model write both
    # neighbouring keys. Nudge the pitch onto the keys; that also changes the speed by the same tiny amount,
    # so every time the model reports is scaled back by `stretch` afterwards.
    off_tune = float(librosa.estimate_tuning(y=audio, sr=SAMPLE_RATE, bins_per_octave=12))   # in keys
    stretch = 1.0
    if abs(off_tune) > 0.1:
        stretch = 2 ** (-off_tune / 12)
        audio = soxr.resample(original, rate * stretch, SAMPLE_RATE)
    progress(5)

    tr = PianoTranscription(device='cpu', checkpoint_path=MODEL)
    # the model runs once per overlapping 10 s segment; count them to report progress
    audio = audio[None, :]
    seg = tr.segment_samples
    audio = np.concatenate((audio, np.zeros((1, int(np.ceil(audio.shape[1] / seg)) * seg - audio.shape[1]))), axis=1)
    segments = tr.enframe(audio, seg)
    done = [0]

    def on_segment(*_):
        done[0] += 1
        progress(5 + 85 * done[0] / len(segments))
    tr.model.register_forward_hook(on_segment)
    od = forward(tr.model, segments, batch_size=1)
    od = {key: tr.deframe(v) for key, v in od.items()}

    c, pedal = candidates(od)
    if not len(c):
        raise SystemExit('ERROR No piano notes were found in this recording.')
    progress(93)
    score, cutoff = realness(warning_signs(od, c))
    c[:, :2] *= stretch                     # back to the recording's own timing (see the tuning nudge)
    pedal = np.asarray(pedal) * stretch
    keep = score >= cutoff
    left = split_hands(c, keep)
    vel = np.clip(np.round(c[:, 3] * 128), 1, 127)

    with open(os.path.join(out_dir, 'notes.json'), 'w') as f:
        json.dump({
            'threshold': round(float(cutoff), 3),
            'tuning_cents': round(off_tune * 100) if stretch != 1.0 else 0,
            'pedal': [[round(float(a), 3), round(float(b), 3)] for a, b in pedal],
            'notes': [[int(c[i, 2]), round(float(c[i, 0]), 3), round(float(c[i, 1]), 3), int(vel[i]),
                       int(left[i]), round(float(score[i]), 3)] for i in range(len(c))],
        }, f, separators=(',', ':'))

    rows = np.column_stack([c[:, :3], vel])
    mid = mido.MidiFile(ticks_per_beat=TICKS)
    conductor = mido.MidiTrack([mido.MetaMessage('set_tempo', tempo=mido.bpm2tempo(120))])
    mid.tracks += [conductor, track('Right hand', rows[keep & ~left]), track('Left hand', rows[keep & left], pedal)]
    mid.save(os.path.join(out_dir, 'result.mid'))
    progress(100)
    print('NOTES', int((keep & ~left).sum()), int((keep & left).sum()), flush=True)


if __name__ == '__main__':
    try:
        main(sys.argv[1], sys.argv[2])
    except SystemExit:
        raise
    except Exception as e:
        print('ERROR', e, flush=True)
        sys.exit(1)
