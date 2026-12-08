; spark-music Csound orchestra: the synthesis and physical-model voices.
; Sampled voices (GM SoundFont) are appended by samples.orchestra_block().
;
; Every note instrument takes the same p-fields:
;   p4 amplitude (0..1)   p5 frequency (Hz, 0 for drums)
;   p6 output channel     p7 reverb send   p8 MIDI velocity (sampled voices)
;   p9 SoundFont key whose sample plays the note (sampled voices)
; Channels 1-6 are the dry parts; 7-8 are the stereo reverb return.
; @NAME@ placeholders are filled in by synth.py.

sr = 44100
ksmps = 16
nchnls = 8
0dbfs = 1

seed @SEED@

giSine  ftgen 0, 0, 65536, 10, 1
gibright = @BRIGHT@
gigrit   = @GRIT@
gifm     = @FM@

garevL init 0
garevR init 0

opcode Grit, a, ai
  ain, iamt xin
  ig = 1 + iamt * 8
  xout tanh(ain * ig) / tanh(ig)
endop

opcode Send, 0, aii
  asig, ich, isend xin
  outch ich, asig
  garevL += asig * isend
  garevR += asig * isend
endop

; ------------------------------------------------------------------ drums

instr kick
  p3 = 0.5
  aenv expon 1, p3, 0.001
  kf   expseg 160, 0.05, 60, 0.45, 42
  a1   poscil aenv, kf, giSine
  aclk rand 0.4
  aclk *= expon(1, 0.006, 0.001)
  Send (a1 + aclk) * p4, p6, p7
endin

instr snare
  p3 = 0.3
  an   rand 1
  an   buthp an, 1500
  an   *= expon(1, p3, 0.0005)
  at   poscil expon(1, 0.08, 0.001), 185, giSine
  Send (0.7 * an + 0.5 * at) * p4, p6, p7
endin

instr hat
  ; Six detuned square waves through a band-pass: the classic metallic hat.
  p3 = 0.09
  a1 vco2 1, 205.3, 2, 0.5
  a2 vco2 1, 304.4, 2, 0.5
  a3 vco2 1, 369.6, 2, 0.5
  a4 vco2 1, 522.7, 2, 0.5
  a5 vco2 1, 540.0, 2, 0.5
  a6 vco2 1, 800.0, 2, 0.5
  am = (a1 + a2 + a3 + a4 + a5 + a6) / 6
  am butbp am, 10000, 4000
  am buthp am, 7000
  Send am * expon(1, p3, 0.001) * p4 * 3, p6, p7
endin

; ------------------------------------------------------------------ bass

instr bass_sub
  aenv madsr 0.005, 0.12, 0.7, 0.05
  a1   vco2 1, p5
  a1   moogladder a1, 150 + gibright^2 * 2000, 0.1
  a2   poscil 0.6, p5, giSine
  aout Grit (a1 + a2) * 0.8, gigrit * 0.8
  Send aout * aenv * p4, p6, p7
endin

instr bass_acid
  aenv madsr 0.003, 0.1, 0.8, 0.03
  kcut expseg 300 + gibright * 4000, 0.18, 180 + gibright * 400, 1, 180 + gibright * 400
  a1   vco2 1, p5
  a1   moogladder a1, kcut, 0.75
  aout Grit a1 * 1.2, gigrit
  Send aout * aenv * p4, p6, p7
endin

instr bass_pluck
  iref = 0.25 + gibright * 0.2
  a1   wgpluck2 0.25, 1, p5, 0.2, iref
  a1   butlp a1, 300 + gibright^2 * 3000
  aout Grit a1 * 2, gigrit * 0.6
  Send aout * linsegr(1, p3, 1, 0.05, 0) * p4, p6, p7
endin

; ------------------------------------------------------------------ chords

instr chords_pad
  aenv madsr 0.25, 0.4, 0.6, 0.6
  a1   vco2 1, p5 * 1.003
  a2   vco2 1, p5 / 1.003
  a3   vco2 1, p5, 12
  aout moogladder (a1 + a2 + a3) / 3, 500 + gibright^2 * 4500, 0.15
  Send aout * aenv * p4, p6, p7
endin

instr chords_epiano
  aenv madsr 0.002, 1.2, 0.4, 0.4
  a1   fmrhode 1, p5, 3 + gibright * 4, 0, 0.004, 4.5, giSine, giSine, giSine, giSine, giSine
  Send a1 * aenv * p4, p6, p7
endin

instr chords_organ
  aenv madsr 0.01, 0.05, 0.9, 0.08
  a1   fmb3 1, p5, 2 + gibright * 4, 0, 0.003, 6, giSine, giSine, giSine, giSine, giSine
  Send a1 * aenv * p4, p6, p7
endin

instr chords_pluck
  a1   wgpluck2 0.3, 1, p5, 0.35, 0.2 + gibright * 0.2
  a1   butlp a1, 800 + gibright^2 * 6000
  Send a1 * linsegr(1, p3, 1, 0.3, 0) * p4, p6, p7
endin

; ------------------------------------------------------------------ lead

instr lead_fm
  aenv madsr 0.01, 0.15, 0.6, 0.08
  kvib poscil 0.004 * linseg(0, 0.3, 1), 5.2, giSine
  kidx = gifm * expseg(1, 0.3, 0.3, 1, 0.3)
  a1   foscili 1, p5 * (1 + kvib), 1, 2, kidx, giSine
  a1   butlp a1, 1200 + gibright^2 * 9000
  aout Grit a1, gigrit
  Send aout * aenv * p4, p6, p7
endin

instr lead_pluck
  a1   wgpluck2 0.2, 1, p5, 0.25, 0.15 + gibright * 0.3
  a1   butlp a1, 1500 + gibright^2 * 9000
  aout Grit a1 * 1.5, gigrit
  Send aout * linsegr(1, p3, 1, 0.15, 0) * p4, p6, p7
endin

instr lead_clarinet
  a1   wgclar 1, p5, -0.3, 0.06, 0.08, 0.15, 5.5, 0.01, giSine
  a1   butlp a1, 1500 + gibright^2 * 9000
  aout Grit a1, gigrit * 0.7
  Send aout * linsegr(1, p3, 1, 0.08, 0) * p4, p6, p7
endin

instr lead_flute
  a1   wgflute 1, p5, 0.32, 0.08, 0.08, 0.05, 5, 0.02, giSine
  a1   butlp a1, 2000 + gibright^2 * 9000
  aout Grit a1, gigrit * 0.5
  Send aout * linsegr(1, p3, 1, 0.08, 0) * p4, p6, p7
endin

instr lead_bowed
  kenv linsegr 0, 0.08, 1, p3, 1, 0.15, 0
  a1   wgbow kenv, p5, 3, 0.127236, 4.5, 0.006, giSine
  a1   butlp a1, 1500 + gibright^2 * 9000
  aout Grit a1, gigrit * 0.7
  Send aout * p4, p6, p7
endin

; ------------------------------------------------------------------ space

instr reverb
  aL, aR reverbsc garevL, garevR, @ROOM@, 2500 + gibright * 8000
  outch 7, aL, 8, aR
  clear garevL, garevR
endin
