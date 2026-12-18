'use strict';

// The station and worker share only audio. Search the 36-second window in
// 125 ms steps, then compare the aligned samples at full resolution.
const rate = 8000;
const frame = rate / 8;

function similarity(reference, recording, offset, start, stride) {
  let dot = 0, refEnergy = 0, heardEnergy = 0;
  for (let i = start; i < start + frame; i += stride) {
    const a = reference[i], b = recording[i + offset];
    dot += a * b;
    refEnergy += a * a;
    heardEnergy += b * b;
  }
  const floor = frame / stride * 0.000001;
  if (refEnergy < floor) return null;
  return heardEnergy < floor ? 0 : dot / Math.sqrt(refEnergy * heardEnergy);
}

function inspect(reference, recording) {
  const coverage = recording.length / (36 * rate);
  if (coverage < 1) {
    return {outcome:'unverified', coverage, confidence:null, matchedSeconds:null,
      reason:'The listener disconnected. The available audio cannot establish a full airing.'};
  }
  let offset = 0, best = 0;
  for (let shift = 0; shift <= recording.length - reference.length; shift += frame) {
    let score = 0;
    for (let i = 0; i < reference.length; i += frame * 4) {
      score += Math.max(0, similarity(reference, recording, shift, i, 10) || 0);
    }
    if (score > best) { best = score; offset = shift; }
  }
  let matches = 0, audible = 0, first = -1, last = 0, score = 0;
  for (let i = 0; i < reference.length; i += frame) {
    const correlation = similarity(reference, recording, offset, i, 1);
    if (correlation === null) continue;
    audible++;
    if (correlation >= 0.95) {
      if (first < 0) first = i;
      last = i + frame;
      score += correlation;
      matches++;
    }
  }
  const confidence = matches ? Math.min(1, score / matches) : 0;
  const full = matches === audible && first >= 0 && first < 3 * rate && last > 27 * rate;
  if (full) return {outcome:'heard', matchedSeconds:30, coverage, confidence, offset:offset / rate,
    reason:'The approved ad matched from beginning to end.'};
  if (matches) return {outcome:'shortened', matchedSeconds:Math.min(29.875, last / rate),
    coverage, confidence, offset:offset / rate, reason:'Only part of the ad could be verified. Review the recording before releasing the hold.'};
  return {outcome:'missed', matchedSeconds:0, coverage, confidence,
    reason:'The listener covered all 36 seconds and found no match.'};
}

self.onmessage = ({data}) => {
  self.postMessage(inspect(data.reference, data.recording));
};
