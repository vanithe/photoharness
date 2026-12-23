// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Michael Foresto
"use strict";
const $ = s => document.querySelector(s), main = $("#main");
// Builds elements from text only, so a file name can never become markup.
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && k !== "list") e[k] = v; else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
  return e;
}
// replaceChildren turns null into the word "null", so empty slots are dropped first.
const fill = (el, ...kids) => el.replaceChildren(...kids.flat().filter(k => k !== null && k !== undefined && k !== false && k !== ""));
async function call(url, body) {
  const r = await fetch(url, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  if (r.status === 403) throw new Error("This page has expired. Open the link photoharness printed when it started.");
  const d = await r.json();
  if (d.error) throw new Error(d.error);
  return d;
}
const num = n => Number(n || 0).toLocaleString();
const many = (n, one, more) => `${num(n)} ${n === 1 ? one : more || one + "s"}`;
const size = b => !b ? "0 KB" : b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : b >= 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB";
const MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
const nice = p => { const [y, m, d] = p.split("/"); return d ? `${MONTHS[m - 1]} ${+d}, ${y}` : m ? `${MONTHS[m - 1]} ${y}` : y; };
const day = iso => iso ? nice(iso.slice(0, 10).replaceAll("-", "/")) : "No date";
let toastTimer;
function toast(text, undo, bad) {
  const t = $("#toast"); clearTimeout(toastTimer);
  fill(t, h("span", {}, text), undo ? h("button", {onclick: () => { t.className = ""; undo(); }}, "Undo") : h("button", {onclick: () => t.className = ""}, "Close"));
  t.className = bad ? "on bad" : "on"; toastTimer = setTimeout(() => t.className = "", bad ? 12000 : 9000);
}
const act = fn => async ev => { const b = ev?.currentTarget; if (b) b.disabled = true; try { await fn(); } catch (e) { toast(e.message, null, true); } finally { if (b) b.disabled = false; } };

let S = null, view = 0;
async function state() {
  S = await call("/api/state");
  $("#n-find").textContent = S.copies ? num(S.copies) : ""; $("#n-library").textContent = S.library ? num(S.library) : "";
  const odd = S.kinds.screenshot + S.kinds.graphic; $("#n-others").textContent = odd ? num(odd) : ""; $("#n-deleted").textContent = S.deleted ? num(S.deleted) : "";
  $("#n-aside").textContent = S.aside ? num(S.aside) : ""; $("#n-problems").textContent = S.problems ? num(S.problems) : "";
  $("#ver").textContent = "Version " + S.version + " \u00b7 \u00a9 2026 Michael Foresto \u00b7 MIT license";
  return S;
}
const pic = (p, cls) => p.status === "ok" ? h("img", {src: `/thumb/${p.sha}`, alt: p.name, loading: "lazy", className: cls || ""}) : h("em", {}, `No preview: ${p.name}`);

// --- deleting, always in two steps
const wait = ms => new Promise(r => setTimeout(r, ms));
async function finish() { do { await wait(250); await state(); } while (S.job.running); if (S.job.error) throw new Error(S.job.error); return S.job.result || {}; }
function ask(title, lines, yes, go) {
  const d = $("#ask"), msg = h("p", {className: "bad"}), b = h("button", {className: "danger", onclick: async () => {
    b.disabled = true; b.textContent = "Working\u2026"; try { await go(); d.close(); } catch (e) { msg.textContent = e.message; b.disabled = false; b.textContent = yes; } }}, yes);
  fill(d, h("h2", {style: "margin-top:0"}, title), lines.map(l => l && h("p", {}, l)), msg, h("div", {className: "row"}, b, h("button", {onclick: () => d.close()}, "Cancel")));
  d.showModal();
}
async function remove(what, reload) {
  const c = await call("/api/deletecheck", what);
  ask(`Delete ${many(c.photos, "picture")}?`, [
    c.files ? `This takes away ${many(c.files, "file")} (${size(c.bytes)}), counting every copy photoharness knows about, including ones it sorted for you.` : "There are no loose files to remove. It will just be left out from now on.",
    c.files ? "They move to a \u201cphotoharness deleted\u201d folder on the same drive. You can put them back until you choose Delete for good." : null,
    c.zips ? `${many(c.zips, "copy", "copies")} inside zip files can't be removed, but won't be used.` : null], c.files ? "Delete" : "Leave out", async () => {
    await call("/api/delete", what); const r = await finish(); $("#look").close(); await reload();
    toast(`Deleted ${many(r.photos, "picture")}.` + (r.failed.length ? ` ${many(r.failed.length, "file")} couldn't be moved: ${r.failed[0].reason}` : "") + (r.back ? ` ${many(r.back, "look-alike")} came back from Set aside.` : ""),
      act(async () => { const b = await call("/api/putback", {batch: r.batch}); await state(); await reload(); if (b.failed.length) toast(b.failed[0].reason, null, true); }), r.failed.length > 0);
  });
}
// A grid of pictures you can tick. `extra(selected, reload)` adds page-specific buttons to the bar.
function gallery(url, reload, extra, caption) {
  const on = new Set(), grid = h("div", {className: "grid"}), more = h("div", {className: "row"}), bar = h("div", {className: "picked", role: "region", ariaLabel: "Ticked pictures"}); let page = 0;
  const paint = () => { bar.classList.toggle("on", on.size > 0);
    fill(bar, h("b", {}, `${num(on.size)} ticked`), extra ? extra(on) : null, h("button", {className: "danger", onclick: act(() => remove({shas: [...on]}, reload))}, "Delete"),
      h("button", {className: "quiet", onclick: () => { on.clear(); grid.querySelectorAll("input").forEach(i => i.checked = false); paint(); }}, "Clear")); };
  const tick = h("button", {onclick: () => { grid.querySelectorAll("input").forEach(i => { i.checked = true; on.add(i.value); }); paint(); }}, "Tick all shown");
  const add = x => { grid.append(...x.photos.map(p => h("figure", {className: "print"}, h("div", {className: "tile"}, h("button", {className: "pic", ariaLabel: `Look closer at ${p.name}`, onclick: () => look([p], reload)}, pic(p)),
      h("label", {className: "tick"}, h("input", {type: "checkbox", value: p.sha, ariaLabel: `Tick ${p.name}`, onchange: e => { e.target.checked ? on.add(p.sha) : on.delete(p.sha); paint(); }}))), h("figcaption", {}, p.name, caption ? caption(p) : null))));
    fill(more, x.photos.length ? tick : null, grid.childElementCount < x.total ? h("button", {onclick: act(async () => add(await call(`${url}&page=${++page}`)))}, "Show more") : null); };
  return {box: h("div", {}, grid, more, bar), add};
}
const markAs = (on, kind, reload) => act(async () => { await call("/api/kind", {shas: [...on], kind}); await state(); await reload(); });
const guess = p => p.guess ? h("div", {}, h("span", {className: "tag guess"}, "Date is a guess")) : null;

// --- choosing folders
function choose(title, done) {
  const d = $("#pick");
  const go = async path => {
    try {
      const f = await call("/api/folders?path=" + encodeURIComponent(path));
      fill(d, h("h2", {style: "margin-top:0"}, title), h("p", {className: "mut"}, f.path || "Pick a starting place"),
        h("ul", {className: "list"}, f.up !== null ? h("li", {}, h("button", {onclick: () => go(f.up)}, "Up one level")) : null,
          f.dirs.map(x => h("li", {}, h("button", {onclick: () => go(x.path)}, x.name)))),
        h("div", {className: "row"}, f.path ? h("button", {className: "go", onclick: () => { d.close(); done(f.path); }}, "Use this folder") : null, h("button", {onclick: () => d.close()}, "Cancel")));
    } catch (e) { toast(e.message, null, true); }
  };
  go(""); d.showModal();
}

// --- Find photos
let roots = null;
async function rules() {
  const save = d => act(async () => { await call("/api/settings", d); await state(); fill(box, await rules()); }), box = h("div"), left = await call("/api/ignored");
  const row = (p, note, label, go) => h("li", {}, h("span", {}, p, note ? h("small", {className: "mut"}, " " + note) : null), h("button", {className: "quiet", onclick: go}, label));
  fill(box, h("label", {className: "row"}, h("input", {type: "checkbox", checked: S.system, onchange: save({system: !S.system})}), "Ignore Windows, program, game and hidden folders"),
    h("h3", {}, "Also ignore"), h("ul", {className: "rules"}, S.ignore.map(p => row(p, "", "Stop ignoring", save({ignore: S.ignore.filter(x => x !== p)})))),
    h("button", {onclick: () => choose("Ignore a folder", p => save({ignore: [...new Set([...S.ignore, p])]})())}, "Ignore a folder"),
    S.allow.length ? [h("h3", {}, "Always look in"), h("ul", {className: "rules"}, S.allow.map(p => row(p, "", "Remove", save({allow: S.allow.filter(x => x !== p)}))))] : null,
    left.length ? [h("h3", {}, "Skipped last time"), h("ul", {className: "rules long"}, left.filter(x => !S.allow.includes(x.path)).map(x => row(x.path, x.why, "Look in here", save({allow: [...S.allow, x.path]}))))] : null,
    h("p", {className: "mut"}, "Changes apply the next time you search."));
  return box;
}
async function find() {
  const mine = view, start = await call("/api/folders?path=");
  const folders = await rules();
  if (mine !== view) return;
  roots = roots || new Set(S.roots);
  if (S.job.running) return progress(mine);
  const known = start.dirs.map(d => d.path), extra = [...roots].filter(r => !known.includes(r)).map(p => ({path: p, name: p}));
  const box = d => h("li", {}, h("label", {}, h("input", {type: "checkbox", checked: roots.has(d.path), onchange: e => { e.target.checked ? roots.add(d.path) : roots.delete(d.path); }}),
    h("span", {}, d.name, d.name !== d.path ? h("small", {}, " " + d.path) : null)));
  const px = h("input", {type: "number", min: 0, max: 4000, value: S.min_px, style: "width:110px", id: "px"});
  const j = S.job, L = S.last_scan;
  fill(main, h("h1", {}, S.copies ? "Your photos so far" : "Where are your photos?"),
    j.kind === "scan" && j.error ? h("p", {className: "bad"}, "The search stopped: " + j.error) : null,
    j.kind === "scan" && j.stopped ? h("p", {}, "Stopped. What was found is saved, and searching again picks up where it left off.") : null,
    S.copies ? h("div", {className: "stats"},
      h("div", {}, h("b", {}, num(S.copies)), h("span", {}, "Photo files found"), h("small", {}, L?.archives ? `including inside ${many(L.archives, "zip")}` : "")),
      h("div", {}, h("b", {}, num(S.distinct)), h("span", {}, "Different photos")),
      h("div", {}, h("b", {}, num(S.copies - S.distinct)), h("span", {}, "Exact duplicates"), h("small", {}, S.copies > S.distinct ? `${size(S.extra_bytes)} of repeats, handled for you` : ""))) : null,
    S.copies ? h("div", {className: "row"}, h("button", {className: "go", onclick: () => location.hash = "duplicates"}, "Check look-alikes"), h("button", {onclick: () => location.hash = "library"}, "See them by date")) : null,
    h("div", {className: "panel"}, h("h2", {}, S.copies ? "Search again" : "Pick drives and folders"),
      h("p", {className: "mut"}, "Folders inside these are included, and so are zip files, even zips inside zips. Searching only reads your files."),
      h("ul", {className: "places"}, [...start.dirs, ...extra].map(box)),
      h("div", {className: "row"}, h("button", {onclick: () => choose("Add a folder", p => { roots.add(p); show(); })}, "Add another folder")),
      h("details", {}, h("summary", {}, `Folders to ignore${S.left_out ? ` (${num(S.left_out)} skipped last time)` : ""}`), folders),
      h("div", {className: "row"}, h("label", {htmlFor: "px"}, "Skip pictures smaller than"), px, h("span", {}, "pixels, such as icons")),
      h("div", {className: "row"}, h("button", {className: S.copies ? "dark" : "go", onclick: act(async () => { await call("/api/scan", {roots: [...roots], min_px: +px.value}); await state(); show(); })}, S.copies ? "Search again" : "Find my photos"))),
    L ? h("p", {className: "mut"}, "Left out of the last search: ", many(L.small || 0, "small picture"), ", ", many(L.videos || 0, "video"), L.cloud ? `, ${many(L.cloud, "file")} stored only online` : "", ".") : null);
}
async function progress(mine) {
  while (mine === view) {
    const j = S.job, c = j.count || {};
    if (!j.running) { if (j.kind === "copy" && location.hash !== "#copy") toast("Copying finished."); return show(); }
    const known = j.total > 0, pct = known ? Math.round(100 * j.done / j.total) : 0;
    const title = j.kind === "copy" ? "Copying your photos" : j.kind === "delete" ? "Moving deleted pictures" : j.kind === "empty" ? "Deleting for good" : j.phase === "kinds" ? "Telling photos from screenshots" : j.phase === "compare" ? "Comparing photos" : "Finding your photos";
    fill(main, h("h1", {}, title),
      h("div", {className: "bar" + (known ? "" : " wait"), role: "progressbar", ariaLabel: title}, h("i", {style: known ? `width:${pct}%` : ""})),
      j.kind !== "scan" || known ? h("p", {}, `${num(j.done)} of ${num(j.total)}`) : h("div", {className: "stats"},
        h("div", {}, h("b", {}, num(c.photos)), h("span", {}, "Photo files")), h("div", {}, h("b", {}, num(c.archives)), h("span", {}, "Zips opened")), h("div", {}, h("b", {}, num(c.problems)), h("span", {}, "Couldn't read"))),
      h("p", {className: "now", title: j.now}, j.now || "\u00a0"),
      h("div", {className: "row"}, h("button", {onclick: act(() => call("/api/stop", {}))}, "Stop")),
      h("p", {className: "mut"}, "You can leave this page. Stopping is safe, and starting again continues from here."));
    await new Promise(r => setTimeout(r, 700));
    if (mine !== view) return;
    try { await state(); } catch (e) { toast("photoharness isn't answering. Check that its window is still open.", null, true); return; }
  }
}

// --- Reviewing groups, shared by Duplicates and Not photos
// The default answer differs: photos keep the best one, everything else is deleted. Nothing happens until you approve.
const label = m => m === 100 ? "Same picture" : `${m}% alike`;
const PER_PAGE = 5;  // groups shown when approving one at a time
async function review(kind, mine) {
  const photo = kind === "photo", off = photo ? "Set aside" : "Delete", box = h("div"), sum = h("div"), list = h("div"), bar = h("div", {className: "picked", role: "region", ariaLabel: "Approve"});
  const said = new Map();  // your own answers by picture, kept while the list reloads
  let match = S.match, limit = S.batch || PER_PAGE, groups = [], t;
  const keeps = (g, i) => { const p = g.photos[i]; return said.has(p.sha) ? said.get(p.sha) : photo && i === 0; };
  const split = g => { const keep = [], drop = []; g.photos.forEach((p, i) => (keeps(g, i) ? keep : drop).push(p)); return {keep, drop}; };
  const load = async () => {
    const want = match, d = await call(`/api/groups?kind=${kind}&match=${want}&limit=${limit}`);
    if (mine !== view || want !== match) return;
    groups = d.groups;
    fill(sum, h("p", {}, !d.total ? photo ? "Nothing left to check at this setting." : "You've been through all of these. Anything you kept is still under See them all."
        : photo ? `${many(d.total, "group")} left, ${many(d.extra, "possible repeat")}.` : `${many(d.total, "group")} left, ${many(d.pictures, "picture")}. Biggest groups first.`),
      photo && d.same ? h("div", {className: "row"}, h("button", {onclick: act(async () => { const r = await call("/api/same", {}); await after(`Kept the best file and set aside ${many(r.n, "same-picture copy", "same-picture copies")}.`, r.batch, load); })}, `Settle all ${many(d.same, "same-picture group")}`), h("span", {className: "mut"}, "Every pixel matches. Only hidden details, such as the date or location, differ.")) : null);
    fill(list, groups.map(card), !S.batch && d.total > limit ? h("button", {onclick: act(async () => { limit += PER_PAGE; await load(); })}, "Show more groups") : null);
    paint();
  };
  const approve = gs => act(async () => {
    const parts = gs.map(split), r = await call("/api/approve", {kind, groups: parts.map(x => ({keep: x.keep.map(p => p.sha), drop: x.drop.map(p => p.sha)}))});
    const n = parts.reduce((a, x) => a + x.drop.length, 0);
    if (photo) { await after(n ? `Set aside ${many(n, "photo")}.` : "Kept them all.", r.batch, load); }
    else {
      const x = await finish(); await load();
      toast(n ? `Deleted ${many(x.photos, "picture")}, ${many(x.files, "file")} in all.` + (x.failed.length ? ` ${many(x.failed.length, "file")} couldn't be moved: ${x.failed[0].reason}` : "") + (x.back ? ` ${many(x.back, "look-alike")} came back from Set aside.` : "") : "Kept them all.",
        act(async () => { const u = await call("/api/putback", {batch: x.batch, kept: x.kept}); await state(); await load(); if (u.failed.length) toast(u.failed[0].reason, null, true); }), x.failed.length > 0);
    }
    if (S.batch) sum.scrollIntoView({block: "start"});
  });
  const words = gs => { const a = gs.map(split), k = a.reduce((n, x) => n + x.keep.length, 0), d = a.reduce((n, x) => n + x.drop.length, 0); const spots = a.reduce((n, x) => n + x.drop.reduce((m, p) => m + p.n, 0), 0);
    return d ? `${photo ? "set aside" : "delete"} ${num(d)}` + (!photo && spots > d ? ` (${num(spots)} files with exact copies)` : "") + (k ? `, keep ${num(k)}` : "") : `keep all ${num(k)}`; };
  const cap = x => x[0].toUpperCase() + x.slice(1);
  const stuck = gs => photo && gs.some(g => !split(g).keep.length);
  const paint = () => {
    bar.classList.toggle("on", S.batch > 0 && groups.length > 0);
    fill(bar, h("button", {className: photo ? "yes" : "danger", disabled: stuck(groups), onclick: approve(groups)}, `Approve ${many(groups.length, "group")}`),
      h("span", {}, stuck(groups) ? "Keep at least one photo in each group." : cap(words(groups)) + "."));
  };
  const card = g => {
    const el = h("section", {className: "group"}), all = v => { g.photos.forEach(p => said.set(p.sha, v)); draw(); paint(); };
    const draw = () => {
      const ps = g.photos, last = ps[ps.length - 1], top = Math.max(...ps.map(p => p.w * p.h)), {keep, drop} = split(g);
      fill(el, h("h3", {}, ps.length === 1 ? ps[0].name : last.sim === 100 ? "Same picture, different file" : `${ps.length} ${photo ? "photos" : "pictures"}, ${last.sim}% alike or more`),
        g.size > ps.length ? h("p", {className: "mut"}, `Showing ${ps.length} of ${num(g.size)}. The rest come up in the next group.`) : null,
        h("div", {className: "prints"}, ps.map((p, i) => { const k = keeps(g, i); return h("figure", {className: "print" + (k ? "" : " off")},
          h("button", {className: "pic", title: "Look closer", ariaLabel: `Look closer at ${p.name}`, onclick: () => look(ps.length === 1 ? [p] : i ? [ps[0], p] : [ps[0], ps[1]], load)}, pic(p)),
          h("button", {className: "pickme" + (k || photo ? "" : " del"), ariaLabel: `${p.name}: ${k ? "Keep" : off}. Press to change.`, onclick: () => { said.set(p.sha, !k); draw(); paint(); el.querySelectorAll(".pickme")[i].focus(); }}, k ? "Keep" : off),
          h("figcaption", {}, h("b", {}, p.name), h("span", {className: photo && p.w * p.h === top && ps.some(x => x.w * x.h < top) ? "better" : ""}, `${num(p.w)} × ${num(p.h)}`), `, ${size(p.size)}`, h("br"), day(p.date), p.guess ? " (guess)" : "", p.n > 1 ? `, in ${p.n} places` : "",
            i ? h("div", {}, h("span", {className: "tag"}, label(p.sim))) : photo ? h("div", {}, h("span", {className: "tag"}, "Best file")) : null)); })),
        h("div", {className: "row"},
          S.batch ? null : h("button", {className: photo ? "go" : drop.length ? "danger" : "go", disabled: stuck([g]), onclick: approve([g])}, stuck([g]) ? "Keep at least one" : cap(words([g]))),
          drop.length ? h("button", {onclick: () => all(true)}, ps.length === 1 ? "Keep it" : "Keep them all") : null,
          photo ? keep.length !== 1 || keep[0] !== ps[0] ? h("button", {onclick: () => { ps.forEach((p, i) => said.set(p.sha, i === 0)); draw(); paint(); }}, "Keep only the best") : null
            : keep.length ? h("button", {onclick: () => all(false)}, ps.length === 1 ? "Delete it" : "Delete them all") : null,
          photo ? null : h("button", {className: "quiet", onclick: act(async () => { await call("/api/kind", {shas: ps.map(p => p.sha), kind: "photo"}); await state(); await load(); })}, ps.length === 1 ? "This is a photo" : "These are photos")));
    };
    draw(); return el;
  };
  const out = h("output", {}, label(match));
  const slider = h("input", {type: "range", min: 0, max: 20, value: 100 - match, ariaLabel: "How different pictures in a group may be", ariaValueText: label(match),
    oninput: e => { match = 100 - e.target.value; out.textContent = label(match); e.target.ariaValueText = label(match); clearTimeout(t);
      t = setTimeout(act(async () => { S.match = match; limit = S.batch || PER_PAGE; await call("/api/settings", {match}); await load(); }), 200); }});
  const pace = h("select", {id: "pace", onchange: act(async () => { S.batch = +pace.value; limit = S.batch || PER_PAGE; await call("/api/settings", {batch: S.batch}); await load(); })},
    [[0, "One group at a time"], [5, "5 groups at a time"], [10, "10 groups at a time"]].map(([v, t]) => h("option", {value: v, selected: S.batch === v}, t)));
  fill(box, h("div", {className: "panel slide"}, h("h2", {}, photo ? "Look for near matches" : "Group pictures that look alike"), out, slider, h("div", {className: "ends"}, h("span", {}, "Same picture"), h("span", {}, "Resized or re-saved"), h("span", {}, "Loosely similar")),
      h("div", {className: "row ends"}, h("label", {htmlFor: "pace"}, "Approve"), pace)),
    h("p", {}, photo ? "Each group starts with the best photo kept and the rest set aside. Change any answer, then approve." : "Each group starts marked for deletion, including exact copies in other places. Change any answer, then approve. Deleted files can be put back until you delete them for good."), sum, list, bar);
  await load();
  return box;
}

// --- Duplicates
async function duplicates() {
  const mine = view;
  if (!S.copies) return empty("Duplicates");
  const box = await review("photo", mine); if (mine !== view) return;
  fill(main, h("h1", {}, "Duplicates"),
    h("p", {className: "lead"}, S.copies > S.distinct ? `${many(S.copies - S.distinct, "exact duplicate")} already handled: the files match byte for byte, so only one of each is used.` : "No exact duplicates were found."), box,
    S.aside ? h("p", {className: "mut"}, `${many(S.aside, "photo")} set aside so far. The files stay where they are until you delete them from `, h("a", {href: "#aside"}, "Set aside"), ".") : null);
}
async function after(text, batch, reload) {
  await state(); await reload();
  toast(text, batch ? act(async () => { await call("/api/undo", {batch}); await state(); await reload(); }) : null);
}
function look(ps, reload) {
  const d = $("#look");
  fill(d, h("button", {onclick: () => d.close()}, "Close"), h("div", {className: "big"}, ps.map(p => h("figure", {}, p.status === "ok" ? h("img", {src: `/full/${p.sha}`, alt: p.name}) : h("p", {}, "No preview for this file."),
    h("figcaption", {}, h("b", {}, p.name), reload ? h("div", {className: "row"}, h("button", {className: "danger", onclick: act(() => remove({shas: [p.sha]}, reload))}, "Delete")) : null, h("p", {}, `${num(p.w)} × ${num(p.h)}, ${size(p.size)}. ${p.date ? `${day(p.date)}, from ${p.from}.` : "No date found."}`),
      h("ul", {className: "list"}, p.places.map(x => h("li", {}, h("small", {}, x))), p.n > p.places.length ? h("li", {}, h("small", {}, `and ${p.n - p.places.length} more places`)) : null))))));
  d.showModal();
}

// --- Library
async function library(path) {
  const mine = view;
  if (!S.copies) return empty("Library");
  const d = await call("/api/library?path=" + encodeURIComponent(path));
  if (mine !== view) return;
  const parts = path ? path.split("/") : [], special = path && !/^\d/.test(path);
  const crumbs = path ? h("ul", {className: "crumbs"}, h("li", {}, h("a", {href: "#library"}, "All years")), parts.slice(0, -1).map((_, i) => { const p = parts.slice(0, i + 1).join("/"); return h("li", {}, h("a", {href: "#library/" + p}, i ? MONTHS[parts[1] - 1] : p)); })) : null;
  const head = [crumbs, h("h1", {}, path ? special ? path : nice(path) : "Library")];
  if (d.folders) {
    fill(main, ...head.filter(Boolean), path ? "" : h("p", {className: "lead"}, "This is how your folders will look: year, then month, then day. Exact duplicates and anything you set aside or deleted are left out." + (S.others !== "mix" && S.kinds.screenshot + S.kinds.graphic ? " Screenshots and graphics are under Not photos." : "")),
      h("div", {className: "folders"}, d.folders.map(f => h("a", {className: "folder", href: "#library/" + f.path}, h("div", {className: `collage n${f.samples.length}`}, f.samples.map(s => h("img", {src: `/thumb/${s}`, alt: "", loading: "lazy"}))),
        h("h3", {}, /^\d/.test(f.path) ? f.path.length === 7 ? MONTHS[f.path.slice(5) - 1] : nice(f.path) : f.path), h("span", {}, many(f.n, "photo"))))));
    return;
  }
  const again = async () => { const top = scrollY; await library(path); scrollTo(0, top); };
  const g = gallery("/api/library?path=" + encodeURIComponent(path), again, on => h("button", {onclick: markAs(on, "graphic", again)}, "Not a photo"), guess);
  const why = path === "Undated" ? "Nothing in these files or their names says when they were taken." : path === "Could not open" ? "These look damaged. They're still copied, so nothing is lost." : many(d.total, "photo");
  fill(main, ...head.filter(Boolean), h("p", {className: "mut"}, why), g.box); g.add(d);
}

// --- Copy
async function copy() {
  const mine = view;
  if (!S.copies) return empty("Copy to folders");
  if (S.job.running) return progress(mine);
  const j = S.job, r = j.kind === "copy" ? j.result : null, plan = h("div");
  const dest = h("input", {type: "text", id: "dest", value: S.dest, placeholder: "D:\\Photos", onchange: () => check(), autocomplete: "off", spellcheck: false});
  const check = async () => {
    fill(plan); if (!dest.value.trim()) return;
    try {
      const p = await call("/api/plan", {dest: dest.value.trim()}); if (mine !== view) return;
      const fits = p.bytes * 1.01 <= p.free;
      fill(plan, !p.count ? null : h("div", {className: "stats"}, h("div", {}, h("b", {}, num(p.count)), h("span", {}, "Photos to copy"), h("small", {}, p.already ? `${num(p.already)} already there` : "")), h("div", {}, h("b", {}, size(p.bytes)), h("span", {}, "Space needed"), h("small", {}, `${size(p.free)} free`)), h("div", {}, h("b", {}, num(p.folders)), h("span", {}, "Folders"))),
        fits ? "" : h("p", {className: "bad"}, "There isn't enough free space there. Choose another drive."),
        p.leftover ? h("p", {}, `${many(p.leftover, "photo")} you set aside later ${p.leftover === 1 ? "is" : "are"} still in this folder. You can delete ${p.leftover === 1 ? "it" : "them"} from Set aside.`) : "",
        p.count ? h("button", {className: "go", disabled: !fits, onclick: act(async () => { await call("/api/copy", {dest: dest.value.trim()}); await state(); show(); })}, `Copy ${many(p.count, "photo")}`) : h("p", {}, `All ${num(p.already)} photos are already there.`));
    } catch (e) { fill(plan, h("p", {className: "bad"}, e.message)); }
  };
  fill(main, h("h1", {}, "Copy to folders"), h("p", {className: "lead"}, "One of each photo goes into a folder for its year, month and day. Every copy is checked against the original, and the originals stay where they are." + (S.kinds.screenshot + S.kinds.graphic ? {apart: " Screenshots and graphics go in their own folders.", out: " Screenshots and graphics are left out.", mix: " Screenshots and graphics are mixed in."}[S.others] : "")),
    j.kind === "copy" && j.error ? h("p", {className: "bad"}, j.error) : "",
    r ? h("div", {className: "panel"}, h("h2", {}, r.stopped ? "Stopped partway" : "Done"), h("p", {}, `${many(r.copied, "photo")} copied and checked.`), r.failed.length ? h("ul", {className: "list"}, r.failed.slice(0, 200).map(f => h("li", {}, h("b", {}, f.name), " ", f.reason))) : "", h("p", {className: "mut"}, "\u201cphotoharness report.csv\u201d in that folder lists every original and where it went.")) : "",
    h("div", {className: "row"}, h("label", {htmlFor: "dest", style: "width:100%"}, "Put them in"), h("div", {style: "flex:1 1 320px"}, dest), h("button", {onclick: () => choose("Put photos in", p => { dest.value = p; check(); })}, "Browse")),
    plan, h("h2", {}, "What you'll get"), h("div", {className: "tree"}, "2023\n  07\n    15\n      IMG_2041.jpg\n      IMG_2042.jpg\nUndated\nphotoharness report.csv"));
  await check();
}

// --- Not photos
let kind = "screenshot", browse = false;
async function others() {
  const mine = view;
  if (!S.copies) return empty("Not photos");
  const again = async () => { const top = scrollY; await others(); scrollTo(0, top); }, shot = kind === "screenshot";
  let body;
  if (browse) {
    const d = await call("/api/others?kind=" + kind);
    const g = gallery("/api/others?kind=" + kind, again, on => [h("button", {onclick: markAs(on, "photo", again)}, "These are photos"), h("button", {onclick: markAs(on, shot ? "graphic" : "screenshot", again)}, shot ? "Graphics, not screenshots" : "Screenshots")]);
    body = [d.total ? null : h("p", {}, "None found."), g.box,
      d.total ? h("div", {className: "row"}, h("button", {className: "danger", onclick: act(() => remove({all: kind, expect: d.total}, again))}, `Delete all ${num(d.total)}`)) : null];
    g.add(d);
  } else body = await review(kind, mine);
  if (mine !== view) return;
  const tab = (k, t) => h("button", {className: kind === k ? "dark" : "", ariaPressed: String(kind === k), onclick: () => { kind = k; again(); }}, `${t} ${num(S.kinds[k])}`);
  const how = (v, t) => h("button", {className: browse === v ? "dark" : "", ariaPressed: String(browse === v), onclick: () => { browse = v; again(); }}, t);
  const where = h("select", {id: "where", onchange: act(async () => { await call("/api/settings", {others: where.value}); await state(); })},
    [["apart", "Copy them to their own folders"], ["out", "Leave them out of the copy"], ["mix", "Mix them in with my photos"]].map(([v, t]) => h("option", {value: v, selected: S.others === v}, t)));
  fill(main, h("h1", {}, "Not photos"), h("p", {className: "lead"}, "These look like screenshots, drawings, logos or documents. It's a best guess, so skim them before deleting."),
    h("div", {className: "row"}, tab("screenshot", "Screenshots"), tab("graphic", "Graphics and documents")),
    h("div", {className: "row"}, how(false, "Review in groups"), how(true, "See them all")), body,
    h("div", {className: "row"}, h("label", {htmlFor: "where"}, "When copying the ones you keep:"), where));
}

// --- Set aside, deleted, problems
async function aside() {
  const d = await call("/api/aside?page=0");
  const g = gallery("/api/aside?", aside, on => h("button", {onclick: act(async () => { for (const sha of on) await call("/api/restore", {sha}); await state(); await aside(); })}, "Bring back"));
  fill(main, h("h1", {}, "Set aside"), h("p", {className: "lead"}, d.total ? "These won't be copied. The files are still where they were, unless you delete them." : "Photos you set aside while checking duplicates show up here."), g.box,
    d.total ? h("div", {className: "row"}, h("button", {className: "danger", onclick: act(() => remove({all: "aside", expect: d.total}, aside))}, `Delete all ${num(d.total)}`)) : null);
  g.add(d);
}
async function deleted() {
  const d = await call("/api/gone?"), grid = h("div", {className: "grid"}), more = h("div", {className: "row"}); let page = 0;
  const back = shas => act(async () => { const r = await call("/api/putback", {shas}); await state(); await deleted(); toast(r.failed.length ? r.failed[0].reason : `Put back ${many(shas.length, "picture")}.`, null, r.failed.length > 0); });
  const add = x => { grid.append(...x.photos.map(p => h("figure", {className: "print"}, h("button", {className: "pic", ariaLabel: `Look closer at ${p.name}`, onclick: () => look([p])}, pic(p)), h("button", {onclick: back([p.sha])}, p.held ? "Put back" : "Use it again"),
      h("figcaption", {}, p.name, p.n ? h("div", {className: "mut"}, `Still in ${p.places[0]}`) : null))));
    fill(more, grid.childElementCount < x.total ? h("button", {onclick: act(async () => add(await call(`/api/gone?page=${++page}`)))}, "Show more") : null); };
  fill(main, h("h1", {}, "Deleted"), h("p", {className: "lead"}, d.files ? `${many(d.files, "file")} waiting here, taking up ${size(d.bytes)}. That space is freed when you delete them for good.` : d.total ? "The files are gone. These copies are inside zips, or turned up again, and are being left out." : "Pictures you delete wait here until you delete them for good."),
    d.files ? h("div", {className: "row"}, h("button", {className: "danger", onclick: () => ask(`Delete ${many(d.files, "file")} for good?`, [`This frees ${size(d.bytes)} and can't be undone.`], "Delete for good", async () => { await call("/api/empty", {}); const r = await finish(); await deleted(); toast(`${many(r.files, "file")} deleted for good, ${size(r.bytes)} freed.` + (r.failed.length ? ` ${num(r.failed.length)} left: ${r.failed[0].reason}` : ""), null, r.failed.length > 0); })}, "Delete for good")) : null,
    d.drives.length ? h("p", {className: "mut"}, "Kept in ", d.drives.join(", ")) : null, grid, more);
  add(d);
}
async function problems() {
  const d = await call("/api/problems");
  fill(main, h("h1", {}, "Couldn't read"), h("p", {className: "lead"}, d.length ? "These were skipped, so photos inside them may be missing from your library." : "Nothing was skipped because of an error."),
    h("ul", {className: "list"}, d.map(p => h("li", {}, h("b", {}, p.where), h("br"), p.reason))));
}
function empty(title) { fill(main, h("h1", {}, title), h("p", {className: "lead"}, "Find your photos first. This page fills in after that."), h("button", {className: "go", onclick: () => location.hash = "find"}, "Find photos")); }

async function show() {
  view++;
  const [name, ...rest] = decodeURIComponent(location.hash.slice(1) || "find").split("/");
  document.querySelectorAll(".side a").forEach(a => a.getAttribute("href") === "#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  try { await state(); await ({find, duplicates, others, copy, aside, deleted, problems, library: () => library(rest.join("/"))}[name] || find)(); }
  catch (e) { toast(e.message, null, true); }
}
addEventListener("hashchange", () => { $("#toast").className = ""; scrollTo(0, 0); show().then(() => main.focus({preventScroll: true})); });
show();
