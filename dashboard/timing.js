// The bridge repeats two ordered windows. Only timing rows have a sequence.
// Keep changes, not snapshots, and use a local offset only across clock resets.
const timing = (() => {
  const cues = ['Default','Dischord','Chorus','Cool Manual','Stomp','Verse','Warm Manual',
    'Big Rock Ending','Blackout Fast','Blackout Slow','Blackout Spotlight','Cool Automatic',
    'Flare Fast','Flare Slow','Frenzy','Intro','Harmony','Silhouettes','Silhouettes Spotlight',
    'Searchlights','Strobe Fastest','Strobe Fast','Strobe Medium','Strobe Slow','Strobe Off',
    'Sweep','Warm Automatic','Keyframe First','Keyframe Next','Keyframe Previous','Menu','Score','No cue'];
  const integer = n => Number.isSafeInteger(n) && n >= 0;
  const isBeat = e => e.kind === 'measure' || e.kind === 'strong';
  const kinds = {measure:'Measure', strong:'Strong', next:'Next accepted', mask:'Mask change'};
  const seconds = ms => (ms/1000).toFixed(ms%10 ? 3 : 2) + ' s';
  const nameOf = cue => cues[cue] ?? 'Unknown at this point';
  const label = e => e.kind === 'gap' ? 'Gap · ' + e.value :
    e.kind === 'context' ? e.source + ' · ' + nameOf(e.value) :
    e.kind === 'cue' ? nameOf(e.value) : kinds[e.kind];
  const group = e => isBeat(e) ? 'beat' : e.kind === 'context' ? 'cue' : e.kind;
  const live = {rows:[], samples:[], before:{}, start:0, end:0};
  let previous, invalidation, supported = false, shift = 0, segmentStart, lastSample;
  let frozen, selection, chart, stops, fraction;
  let marks = [], newest = [], source, paused, clock;
  const railCanvas = byId('beat-rail');

  function valid(kit) {
    const feed = kit?.timing;
    const n = kit?.now_ms;
    const recent = stamp => integer(stamp) && stamp <= n && n-stamp <= 1000;
    if (!integer(n) || !integer(feed?.seq) || !integer(feed.segment) ||
        !integer(feed.game_beat_seq) || !['game','none','test'].includes(feed.source) ||
        !Array.isArray(feed.events) || feed.events.length > 128 ||
        !Array.isArray(kit.events) || kit.events.length > 256) return false;
    return feed.events.every((row,i,rows) => {
      if (!Array.isArray(row) || row.length !== 4) return false;
      const [seq,ms,kind,cue] = row;
      return integer(seq) && seq === feed.seq-rows.length+i+1 && recent(ms) &&
        (!i || ms >= rows[i-1][1]) && (kind === 'cue' ? integer(cue) && cue < cues.length :
          ['measure','strong','next'].includes(kind) && cue === null);
    }) && kit.events.every((row,i,rows) => Array.isArray(row) && row.length === 5 && recent(row[0]) &&
      (!i || row[0] >= rows[i-1][0]) && visuals.bytes(row.slice(1),4));
  }

  function invalidate(reason) {
    if (previous) invalidation = reason;
    if (document.activeElement === byId('inspect')) byId('stateLine').focus();
    supported = false;
    marks = newest = [];
    source = null;
    railCanvas.hidden = true;
    put('beat-age','');
    byId('inspect').hidden = byId('beat-line').hidden = true;
  }

  // A predecessor is context, never a new event at the left edge.
  function trim() {
    live.start = Math.max(live.start, live.end-8000);
    let cut = Math.max(0, live.rows.length-1024);
    if (cut) {
      live.truncated = live.rows[cut].ms;
      live.start = Math.max(live.start, live.truncated);
    }
    while (cut < live.rows.length && live.rows[cut].ms < live.start) cut++;
    for (const row of live.rows.splice(0,cut)) {
      if (row.kind === 'gap') live.before = {gap:row};
      else live.before[group(row)] = row;
    }
    while (live.samples.length && live.samples[0].ms < live.start) live.samples.shift();
  }

  function collectSample(p, now, eligible) {
    const stamp = p?.sample_ms;
    if (!eligible || !integer(stamp) || stamp > now || stamp < segmentStart ||
        p.source !== 'live' || !integer(p.cells) || !p.cells || p.cells > 60 ||
        !visuals.bytes(p.strip,3*p.cells)) {
      if (live.samples.at(-1)?.rgb) live.samples.push({ms:now+shift});
      return;
    }
    if (stamp === lastSample) return;
    lastSample = stamp;
    const ms = stamp + shift;
    if (ms < live.samples.at(-1)?.ms) return;
    const bin = Math.floor(ms/100);
    if (live.samples.at(-1)?.bin === bin) live.samples.pop();
    live.samples.push({ms, bin, rgb:Uint8Array.from(p.strip)});
    while (live.samples.length > 80) live.samples.shift();
  }

  function boundary(m, kit, time) {
    if (!previous) return '';
    if (invalidation) return invalidation;
    const f = kit.timing;
    if (kit.now_ms < previous.now || f.seq < previous.seq ||
        f.game_beat_seq < previous.beats || f.segment < previous.segment) return 'Restart';
    if (kit.now_ms-previous.now >= 1000 || time-previous.receipt >= 1000) return 'Missing window';
    if (f.source !== previous.source || f.segment !== previous.segment || m.state !== previous.state)
      return m.state === 'paused' ? 'Paused' : 'Source or segment changed';
    const first = f.events.find(e => e[0] > previous.seq);
    if (f.seq > previous.seq && (!first || first[0] !== previous.seq+1 || first[1] < previous.now))
      return 'Missing sequence';
    const stamp = m.data.preview?.sample_ms;
    if (integer(stamp) && stamp < lastSample) return 'Sample clock reset';
    const overlap = kit.events.filter(row => row[0] === previous.floor);
    if (overlap.some((row,i) => i < previous.seen && row.slice(1).join() !== previous.order[i]))
      return 'Mask window changed';
    if (kit.events.length === 256 && kit.events[0][0] > previous.now) return 'Mask window full';
    return '';
  }

  function ingest(m) {
    const d = m.data, kit = d.stagekit, p = d.preview;
    // Only live samples carry a stamp. An idle or dark strip has none by design.
    if (!valid(kit) || (p?.source === 'live' && p.sample_ms === undefined)) {
      const gap = supported;
      invalidate('Timing unavailable');
      return {gap, beats:[]};
    }
    const feed = kit.timing, now = kit.now_ms;
    const time = performance.now();
    const gap = boundary(m, kit, time);
    const first = !previous;
    const pausedNow = m.state === 'paused';
    const active = (feed.source === 'game' && m.state === 'playing') ||
      (feed.source === 'test' && m.test);
    supported = true;
    byId('inspect').hidden = byId('beat-line').hidden = false;
    if (first || gap) {
      if (first) {
        live.start = Math.min(now, feed.events[0]?.[1] ?? now, kit.events[0]?.[0] ?? now,
          integer(p?.sample_ms) && now-p.sample_ms <= 200 ? p.sample_ms : now);
      } else {
        // An outage can include a bridge restart. Keep the elapsed browser
        // interval even when the new clock starts near zero.
        const elapsed = Math.max(1,Math.round(time-previous.receipt));
        if (now+shift <= live.end || invalidation || elapsed >= 1000)
          shift = Math.max(shift,live.end+elapsed-now);
        live.rows.push({kind:'gap', ms:live.end+1, value:gap});
      }
      // A new segment has its own cleared feed. The first accepted edge
      // can precede the first snapshot of the new source.
      segmentStart = first ? live.start : now;
      if (gap === 'Source or segment changed' && feed.segment !== previous.segment)
        segmentStart = Math.min(now,Math.max(previous.now+1,feed.events[0]?.[1] ?? now));
      lastSample = null;
      if (gap !== 'Paused' || source !== 'game') {
        marks = newest = [];
        railCanvas.hidden = true;
      }
      const id = m.song ? m.game.cue?.id : d.cue_id;
      live.rows.push({ms:segmentStart+shift, kind:'context',
        value:integer(id) ? id : null, source:pausedNow ? 'Paused' : labelCase(feed.source)});
    }
    paused = pausedNow;
    if (!paused || source !== 'game') source = active ? feed.source : 'none';
    if (!active && !paused) marks = newest = [];
    if (!paused || first) clock = now;
    const additions = [], beats = [];
    for (const [seq,ms,kind,value] of feed.events) {
      if (!active || ms < segmentStart || (!first && feed.seq >= previous.seq && seq <= previous.seq)) continue;
      additions.push({kind, ms:ms+shift, value});
      if (kind === 'measure' || kind === 'strong') {
        const beat = {ms,kind};
        beats.push(beat);
        newest = [...newest.slice(-11), beat];
      }
    }
    let occurrence = 0;
    let floor = first || gap ? segmentStart : previous.floor;
    let seen = first || gap ? 0 : previous.seen;
    let order = first || gap ? [] : previous.order;
    for (const [i,row] of kit.events.entries()) {
      const ms = row[0];
      occurrence = ms === kit.events[i-1]?.[0] ? occurrence+1 : 1;
      if (ms < floor || (ms === floor && occurrence <= seen)) continue;
      if (ms !== floor) order = [];
      floor = ms;
      seen = occurrence;
      order.push(row.slice(1).join());
      additions.push({kind:'mask', ms:ms+shift, value:row.slice(1)});
    }
    // Stable sort preserves sequence order and same-ms mask occurrences.
    live.rows.push(...additions);
    live.rows.sort((a,b) => a.ms-b.ms);
    live.end = now+shift;
    collectSample(p, now, m.live && !m.stopped);
    trim();
    previous = {now, receipt:time, seq:feed.seq, segment:feed.segment, source:feed.source,
                beats:feed.game_beat_seq, state:m.state, floor, seen, order};
    invalidation = null;
    return {enabled:true, gap, beats};
  }

  function accept(beat) {
    marks = [...marks.slice(-11), beat];
  }
  function rail(reduced) {
    const list = reduced ? newest : marks;
    const last = list.at(-1);
    const prefix = paused ? 'Paused · ' : source === 'test' ? 'Test · ' : '';
    put('beat-age', prefix + (last ? kinds[last.kind] + ' · ' +
      (Math.max(0,clock-last.ms)/1000).toFixed(1)+' s ago' : '—'));
    if (!supported) return [];
    const pixels = new Uint8Array(48*2*3);
    list.forEach((beat,i) => {
      const x = (12-list.length+i)*4+1;
      if (beat.kind === 'measure') pixels.set([208,248,111],x*3);
      pixels.set([208,248,111],(48+x)*3);
    });
    return [visuals.band('rail',railCanvas,pixels,2)];
  }

  // Freeze shallow copies of immutable entries. Only this tab holds samples.
  function freeze() {
    frozen = {...live, rows:live.rows.slice(), samples:live.samples.slice(), before:{...live.before}};
    const {start,end,rows,samples} = frozen;
    const duration = end-start;
    const width = Math.max(1,Math.ceil(duration/100));
    const columns = Array(width).fill(null);
    for (const sample of samples) {
      if (!sample.rgb) continue;
      const col = Math.floor((sample.ms-start)/100);
      columns[Math.min(width-1,col)] = sample;
    }
    const pixels = new Uint8Array(width*60*3);
    columns.forEach((sample,x) => {
      for (let y=0; y<60; y++) {
        if (!sample) continue;
        const cell = Math.floor(y*sample.rgb.length/180);
        pixels.set(sample.rgb.slice(3*cell,3*cell+3),3*(y*width+x));
      }
    });
    chart = visuals.band('timing-chart',byId('history'),pixels,60,columns.map(s => !s));
    const history = byId('history');
    history.onclick = event => {
      const rect = history.getBoundingClientRect();
      const col = Math.max(0,Math.min(width-1, Math.floor((event.clientX-rect.left)*width/rect.width)));
      select(columns[col]?.ms ?? start+col*100);
    };
    const span = duration < 8000 ? (duration/1000).toFixed(1) : '8';
    const gaps = rows.filter(e => e.kind === 'gap').length;
    put('collected','Frozen · '+new Date().toLocaleTimeString()+' · '+span+' s'+
      (duration < 8000 ? ' collected' : '')+
      (gaps ? ' · '+gaps+(gaps === 1 ? ' gap' : ' gaps') : '')+
      (frozen.truncated >= start ? ' · truncated' : ''));
    const slider = byId('scrub');
    slider.max = duration;
    slider.disabled = !duration;
    stops = [...new Set(rows.filter(e => e.kind !== 'context').map(e => e.ms))];
    drawLanes(duration,rows);
    select(end,false);
  }

  function clear(id) {
    const parent = byId(id);
    while (parent.firstChild) parent.removeChild(parent.firstChild);
    return parent;
  }
  function place(parent, left, cls, text, width) {
    const part = document.createElement('span');
    part.className = cls;
    part.style.left = left+'%';
    if (width !== undefined) part.style.width = width+'%';
    part.textContent = text;
    parent.appendChild(part);
  }
  function drawLanes(duration,rows) {
    const axis = clear('axis');
    const pct = ms => 100*(ms-frozen.start)/(duration || 1);
    const lanes = {beat:clear('timing-beats'),next:clear('timing-nexts'),mask:clear('timing-masks')};
    const segments = clear('timing-cues');
    const count = Math.min(8,Math.max(1,Math.round(duration/1000)));
    for (let i=0; i<=count; i++) {
      const stamp = Math.round(duration*i/count);
      place(axis,i*100/count,'',+(stamp/1000).toFixed(3)+'s');
    }
    const keys = new Map();
    const changes = rows.filter(e => ['cue','context','gap'].includes(e.kind));
    const prior = frozen.before.cue || frozen.before.gap;
    if (prior) changes.unshift({...prior,ms:frozen.start});
    for (const [i,e] of changes.entries()) {
      const right = changes[i+1]?.ms ?? frozen.end;
      if (right <= e.ms) continue;
      const width = pct(right)-pct(e.ms);
      if (e.kind === 'gap') {
        place(segments,pct(e.ms),'missing',width < 10 ? '' : 'Gap',width);
        for (const lane of Object.values(lanes)) place(lane,pct(e.ms),'missing','',width);
        continue;
      }
      const name = nameOf(e.value);
      if (!keys.has(name)) keys.set(name,keys.size < 26 ? String.fromCharCode(65+keys.size) : String(keys.size+1));
      const cls = 'cue-block'+(keys.size%2 ? '' : ' alternate');
      const title = width < 25 ? keys.get(name) : name;
      place(segments,pct(e.ms),cls,title,width);
      const key = document.createElement('span');
      key.className = 'cue-key';
      key.textContent = keys.get(name);
      segments.lastChild.appendChild(key);
      segments.lastChild.setAttribute('aria-label',name);
    }
    put('cue-key',Array.from(keys,([name,key]) => key+' is '+name+'.').join(' '));
    const lines = [];
    for (const e of rows) {
      const lane = lanes[group(e)];
      if (lane) place(lane,pct(e.ms),'timing-dot '+e.kind,'');
      const line = seconds(e.ms-frozen.start)+' · '+label(e)+(e.kind === 'mask' ? ' · '+e.value.join(', ') : '');
      lines.push(line);
    }
    put('event-list',lines.join('\n'));
  }

  function select(ms,repaint=true) {
    if (!frozen) return;
    const {start,end,rows,samples,before} = frozen;
    const at = Math.min(end, Math.max(start,ms));
    if (!integer(at)) return;
    const stamp = e => seconds(e.ms-start);
    const relative = at-start;
    const slider = byId('scrub');
    slider.value = relative;
    slider.setAttribute('aria-valuetext',seconds(relative)+' from start of view');
    put('position',seconds(relative));
    fraction = relative/(end-start || 1);
    let state = {...before};
    const ties = [];
    let priorMask;
    for (const e of rows) {
      if (e.ms > at) break;
      if (e.kind === 'gap') {
        state = {};
        priorMask = null;
      } else if (e.kind === 'mask') priorMask = state.mask;
      state[group(e)] = e;
      if (e.ms === at && e.kind !== 'context') ties.push(label(e));
    }
    const {beat,next,mask,cue,gap} = state;
    const sample = samples.findLast(s => s.ms <= at && at-s.ms <= 200 && (!gap || s.ms >= gap.ms));
    selection = sample?.rgb || [];
    put('frameLabel',selection.length ? 'Outgoing sample · '+stamp(sample) : 'No sample');
    const cells = [];
    for (let i=0; i<selection.length; i+=3)
      cells.push((i/3+1)+' ('+selection.slice(i,i+3).join(', ')+')');
    put('cell-values',selection.length ? 'Selected cells in RGB order · '+cells.join(' · ') : 'No sample');
    put('timing-event',ties.join(' + ') || (gap && !cue ? 'Gap' : 'Between events'));
    put('timing-cue',nameOf(cue?.value));
    put('lastBeat',beat ? label(beat)+' · '+stamp(beat) : '—');
    put('lastNext',next ? stamp(next) : '—');
    put('lastMask',mask ? stamp(mask)+' · '+mask.value.join(', ') : '—');
    const manual = [0,3,4,6].includes(cue?.value);
    const fallback = manual && priorMask && (!next || next.ms <= priorMask.ms) && mask.ms >= cue.ms;
    put('insight',gap && !cue ? 'Gap · '+gap.value :
      fallback ? 'The masks changed without a new Next. A tempo fallback is possible.' :
      [11,25,26].includes(cue?.value) ? 'Automatic motion can glide between logical steps.' :
      manual ? 'Manual motion listens for Next. The chart can step between beats.' :
      'The strip is sampled separately from the logical pod.');
    for (const [id,disabled] of [['prev',!(stops[0]<at)],['next',!(stops.at(-1)>at)]]) {
      const button = byId(id);
      if (disabled && document.activeElement === button) slider.focus();
      button.disabled = disabled;
    }
    if (repaint) visuals.paint(desk.model,'scrub');
  }
  // Inspect the indicator together with the proposed strip. Each possible
  // position covers the full playhead, including its two arrowheads.
  function playhead() {
    const gauge = byId('gauge');
    const cursor = byId('cursor');
    const rgb = new Uint8Array(80*3);
    const x = Math.min(79, Math.floor(fraction*80));
    rgb.set([244,246,241],x*3);
    return {
      key:'timing-cursor', rgb,
      bounds(i) {
        const box = visuals.bounds(gauge,i,80);
        return {...box, left:box.left-6, right:box.right+6,
          top:box.top-2, bottom:box.bottom+2,
          area:4*(box.bottom-box.top)+2*12*8};
      },
      draw() {
        cursor.style.left = 100*fraction+'%';
        cursor.hidden = false;
      },
      clear() { cursor.hidden = true; }
    };
  }
  const range = byId('scrub');
  range.oninput = () => { if (frozen) select(frozen.start+Number(range.value)); };
  for (const [id,sign] of [['prev',-1],['next',1]]) {
    byId(id).onclick = () => {
      if (!frozen) return;
      const at = frozen.start+Number(range.value);
      const target = sign < 0 ? stops.findLast(t => t<at) : stops.find(t => t>at);
      if (target !== undefined) {
        select(target);
        if (byId(id).disabled) range.focus();
      }
    };
  }
  function render(m) {
    if (!m.online) invalidate('Stream interrupted');
    if (desk.view === 'timing') {
      put('timing-summary','Now · '+m.headline+' · '+m.output);
      if (!frozen) freeze();
    } else if (frozen) {
      frozen = chart = selection = stops = null;
      byId('history').onclick = null;
      for (const id of ['timing-beats','timing-masks','timing-nexts','timing-cues']) clear(id);
      for (const id of ['event-list','cell-values','cue-key']) put(id,'');
      for (const id of ['history','selected']) {
        byId(id).hidden = true;
        byId(id).width = 0;
      }
    }
  }
  desk.register(render);
  return {ingest,accept,rail,available:() => supported || !!frozen,
    surfaces:() => [chart,playhead(),visuals.band('timing-selected',byId('selected'),selection)]};
})();
