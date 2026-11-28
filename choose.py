"""Picking the copy to keep in each group: folder rules, remembered answers, prompts."""

import os
import sys
from collections import defaultdict

from naming import POLICIES, auto_junk, auto_kin, naturalness
from present import describe, link, tags
from runtime import human

SKIP = object()      # sentinel: a remembered decision to leave a folder-set alone


def sane_tty():
    """Force the terminal back into line mode before prompting, in case some
    child process left it raw (Enter then arrives as a bare ^M and never lands)."""
    try:
        import termios
        fd = sys.stdin.fileno()
        a = termios.tcgetattr(fd)
        a[0] |= termios.ICRNL
        a[3] |= termios.ICANON | termios.ECHO | termios.ISIG
        termios.tcsetattr(fd, termios.TCSANOW, a)
    except Exception:
        pass


Q = "      q       stop here (answers so far are kept in the plan)\n"


def ask(prompt, valid):
    """Prompt on stderr, read from stdin. Returns a lowercased answer in `valid`."""
    sane_tty()
    while True:
        sys.stderr.write(prompt)
        sys.stderr.flush()
        line = sys.stdin.readline()
        if not line:                      # EOF -- treat as quit
            sys.stderr.write("\n")
            return "q"
        ans = line.strip().lower()
        if ans in valid:
            return ans
        sys.stderr.write(f"  ? expected one of: "
                         f"{', '.join(v or 'Enter' for v in valid)}\n")


def branch(path, root, depth):
    """The folder a decision is remembered against: `path` truncated to `depth`
    components below `root`. depth=0 means the file's own folder (exact match).
    """
    d = os.path.dirname(path)
    if depth <= 0:
        return d
    rp = os.path.relpath(d, root)
    if rp == os.curdir:
        return root
    return os.path.join(root, *rp.split(os.sep)[:depth])


def partition(paths, root, depth):
    """Bucket a group's copies by the folder a rule is keyed on. Falls back to
    the exact folders when every copy sits under the same branch.
    """
    for d in (depth, 0) if depth > 0 else (0,):
        by_dir = defaultdict(list)
        for p in paths:
            by_dir[branch(p, root, d)].append(p)
        if len(by_dir) > 1:
            break
    return sorted(by_dir), by_dir


def select(groups, root, note, ask_every=False, depth=1, no_kin=False,
           same_folder='e', by_name=False, no_junk=False):
    """Walk groups, asking which folder to keep. Decisions are remembered per
    set-of-folders, so an X-vs-Y answer is reused for every later X-vs-Y group;
    a group of X, Y, Z is a different set and gets asked separately.

    By default the folder is the top-level branch under the scan root, so
    A/sub1-vs-B/vault1 and A/sub2-vs-B/vault2 are both just A-vs-B: one answer.

    Returns [(size, keep[], remove[])].
    """
    rel = lambda p: os.path.relpath(p, root)
    rules, prefer, plan, auto, skipped, kinned, junked = {}, [], [], 0, 0, 0, 0
    quit_ = False
    # per-rule tally so the user can see how far each answer reached
    tally = defaultdict(lambda: {"groups": 0, "files": 0, "bytes": 0})

    # Work out the real question count up front by replaying every decision the
    # tool makes on its own: one question per distinct folder-set (however many
    # groups share it), plus same-folder groups minus the pairs auto-kin settles.
    keys, singles, auto_pairs, auto_named, auto_junked = {}, 0, 0, 0, 0
    covered = 0                       # groups a rule or an auto-decision resolves
    for size, paths in groups:
        dirs, _ = partition(paths, root, depth)
        if not no_junk and auto_junk(paths):
            auto_junked += 1
        elif by_name:
            auto_named += 1
        elif len(dirs) == 1:
            if same_folder != "ask":
                auto_named += 1
            elif not no_kin and auto_kin(paths):
                auto_pairs += 1
            else:
                singles += 1
        else:
            k = tuple(dirs)
            if k in keys:
                covered += 1          # folded into an earlier answer
            keys[k] = keys.get(k, 0) + 1
    n_ask = len(keys) + singles

    POLICY_NAME = {"e": "most English-looking name", "n": "shortest name",
                   "o": "oldest file"}
    sys.stderr.write(f"\n{len(groups)} duplicate groups\n")
    if auto_junked:
        sys.stderr.write(f"  {auto_junked:>5}  junk name dropped for a real one "
                         f"(--no-auto-junk to keep asking)\n")
    if auto_named:
        sys.stderr.write(f"  {auto_named:>5}  same-folder, settled by "
                         f"{POLICY_NAME[same_folder]} (--same-folder ask to choose)\n")
    if auto_pairs:
        sys.stderr.write(f"  {auto_pairs:>5}  settled automatically "
                         f"(family name vs none)\n")
    if covered:
        sys.stderr.write(f"  {covered:>5}  covered by answering a folder-set once\n")
    sys.stderr.write(f"  {n_ask:>5}  to decide"
                     f"  ({len(keys)} folder-set{'' if len(keys) == 1 else 's'}"
                     f"{f', {singles} same-folder' if singles else ''})\n")
    if n_ask:
        hint = "gN (a folder everywhere)"
        if singles:
            hint = "e/n/o (all same-folder groups) or " + hint
        sys.stderr.write(f"fewer if you answer {hint}\n")

    asked = 0
    # same-folder groups offer no folder to choose, so a naming policy runs by
    # default; --same-folder ask restores the per-group question
    policy = None if same_folder == 'ask' else same_folder
    for gi, (size, paths) in enumerate(groups, 1):
        dirs, by_dir = partition(paths, root, depth)
        key = tuple(dirs)
        pos = f"group {gi}/{len(groups)}"

        # a junk name never survives against a real one, in any folder
        real = None if no_junk else auto_junk(paths)
        if real:
            junked += 1
            plan.append((size, [real], [p for p in paths if p != real]))
            continue

        if len(dirs) == 1:
            # every copy is in one folder, so no folder rule can generalise.
            # A naming policy can, though -- same-folder duplicates are almost
            # always "x.mp4" vs "x (1).mp4", so one answer settles them all.
            if policy:
                auto += 1
                keep = [min(paths, key=POLICIES[policy])]
                plan.append((size, keep, [p for p in paths if p not in keep]))
                continue
            named = auto_kin(paths) if not no_kin else None
            if named:
                # exactly one of two names describes family -- unambiguous,
                # so keep it without asking
                kinned += 1
                plan.append((size, [named], [p for p in paths if p != named]))
                continue
            asked += 1
            sys.stderr.write(f"\n== [{pos} | question {asked}/{n_ask}] "
                             f"{len(paths)} copies x {human(size)} in one folder\n")
            sys.stderr.write(f"   {rel(dirs[0]) or '.'}/\n")
            for i, p in enumerate(paths, 1):
                sys.stderr.write(f"  [{i}] {os.path.basename(p)}"
                                 f"   (english {naturalness(p):.2f})\n")
            opts = [str(i) for i in range(1, len(paths) + 1)] + list(POLICIES) + ["s", "q"]
            ans = ask(f"  Type the number of the file to KEEP. Every other copy "
                      f"goes to the Trash.\n"
                      f"      1-{len(paths)}     keep that file, trash the others\n"
                      f"      e       always keep the most English-looking name\n"
                      f"      n       always keep the shortest name\n"
                      f"      o       always keep the oldest file\n"
                      f"      s       skip: keep every copy in this group\n"
                      f"{Q}  > ", opts)
            if ans == "q":
                quit_ = True
                break
            if ans == "s":
                skipped += 1
                continue
            if ans in POLICIES:
                policy = ans
                sys.stderr.write(f"  -> applying that to all {singles} "
                                 f"same-folder groups\n")
                keep = [min(paths, key=POLICIES[policy])]
            else:
                keep = [paths[int(ans) - 1]]
            plan.append((size, keep, [p for p in paths if p not in keep]))
            continue

        if by_name:
            # name beats folder: keep the best-named copy wherever it lives
            auto += 1
            keep = [min(paths, key=POLICIES["e"])]
            plan.append((size, keep, [p for p in paths if p not in keep]))
            continue

        remembered = None if ask_every else rules.get(key)
        if remembered is None and not ask_every:
            # a global preference wins wherever that folder turns up, whatever
            # else is in the group -- the fastest way through a big tree
            remembered = next((f for f in prefer if f in dirs), None)
        if remembered is SKIP:
            skipped += 1
            continue
        if remembered is not None:
            auto += 1
            remove = [p for d in dirs if d != remembered for p in by_dir[d]]
            record(tally, key, remembered, size, remove)
            plan.append((size, by_dir[remembered], remove))
            continue

        asked += 1
        shared = keys.get(key, 1)
        sys.stderr.write(f"\n== [{pos} | question {asked}/{n_ask}] "
                         f"{len(paths)} copies x {human(size)} "
                         f"(reclaim {human(size * (len(paths) - 1))})\n")
        if shared > 1:
            sys.stderr.write(f"   this answer will also settle {shared - 1} "
                             f"other group{'' if shared == 2 else 's'} "
                             f"in the same folders\n")
        for i, d in enumerate(dirs, 1):
            sys.stderr.write(f"  [{i}] {link(d)}/\n")
            for p in by_dir[d]:
                # show the path under the branch, so it's clear which subfolder
                sys.stderr.write(f"        {link(p)}\n")
        nums = [str(i) for i in range(1, len(dirs) + 1)]
        opts = nums + ["g" + i for i in nums] + ["b", "s", "a", "q"]
        ans = ask(f"  Type the number of the folder to KEEP. Its copy stays; the "
                  f"copies in the other folders go to the Trash.\n"
                  f"      1-{len(dirs)}     keep that folder's copy (remembered for "
                  f"these same folders)\n"
                  f"      g1-g{len(dirs)}   keep that folder's copy everywhere it "
                  f"appears\n"
                  f"      b       ignore folders: always keep the best-named file\n"
                  f"      s       skip: keep every copy in this group\n"
                  f"      a       always skip groups in these folders\n"
                  f"{Q}  > ", opts)
        if ans == "q":
            quit_ = True
            break
        if ans == "b":
            by_name = True
            sys.stderr.write("  -> from here on, keeping the best-named copy in "
                             "every group, whatever folder it is in\n")
            auto += 1
            keep = [min(paths, key=POLICIES["e"])]
            plan.append((size, keep, [p for p in paths if p not in keep]))
            continue
        if ans == "s":
            skipped += 1
            continue
        if ans == "a":
            rules[key] = SKIP
            skipped += 1
            continue

        globally = ans.startswith("g")
        chosen = dirs[int(ans.lstrip("g")) - 1]
        if globally:
            prefer.append(chosen)
            sys.stderr.write(f"  -> keeping {rel(chosen) or '.'}/ wherever it "
                             f"appears, against any other folder\n")
        else:
            rules[key] = chosen
            sys.stderr.write(f"  -> keeping {rel(chosen) or '.'}/ "
                             f"for every future group of these {len(dirs)} folders\n")
        remove = [p for d in dirs if d != chosen for p in by_dir[d]]
        record(tally, key, chosen, size, remove)
        plan.append((size, by_dir[chosen], remove))

    if tally:
        note("\nwhat each answer covered:")
        for (key, chosen), t in sorted(tally.items(),
                                       key=lambda kv: kv[1]["bytes"], reverse=True):
            others = " + ".join(rel(d) or "." for d in key if d != chosen)
            note(f"  keep {rel(chosen) or '.'}/ over {others}"
                 f"  ->  {t['groups']} groups, {t['files']} files, {human(t['bytes'])}")
    if junked:
        note(f"\n{junked} group{'' if junked == 1 else 's'} settled automatically: "
             f"every other name was machine output")
    if kinned:
        note(f"\n{kinned} pair{'' if kinned == 1 else 's'} settled automatically: "
             f"one name mentioned family, the other did not")
    note(f"\n{len(plan)} groups resolved ({auto} auto-applied from {len(rules)} "
         f"folder-set rule{'' if len(rules) == 1 else 's'}, {len(prefer)} global "
         f"preference{'' if len(prefer) == 1 else 's'}"
         f"{', a naming policy' if policy else ''}), {skipped} skipped")
    return plan, quit_


def record(tally, key, chosen, size, remove):
    t = tally[(key, chosen)]
    t["groups"] += 1
    t["files"] += len(remove)
    t["bytes"] += size * len(remove)


def select_videos(groups, root, interactive, match, noun="videos"):
    """Pick a keeper per group. Default is the best quality; ask when interactive.
    `match(a, b)` is None unless a and b are the same footage or picture.
    Returns ([(keep, [remove])], quit?)."""
    plan, auto_rest = [], not interactive
    for gi, g in enumerate(groups, 1):
        if auto_rest:
            plan.append((g[0], g[1:]))
            continue
        reclaim = sum(v["size"] for v in g[1:])
        sys.stderr.write(f"\n== [group {gi}/{len(groups)}] {len(g)} similar {noun} "
                         f"(reclaim up to {human(reclaim)})\n")
        for i, v in enumerate(g, 1):
            tag = f"best{tags(v, True)}" if i == 1 else f"distance {v['dist']:.1f}/63{tags(v)}"
            sys.stderr.write(f"  [{i}] {describe(v)}   {tag}\n        {link(v['path'])}\n")
        nums = [str(i) for i in range(1, len(g) + 1)]
        ans = ask(f"  Type the number to KEEP. Every other copy goes to the "
                  f"Trash.\n"
                  f"      Enter   keep [1] (best), trash the others\n"
                  f"      1-{len(g)}     keep that one, trash the others\n"
                  f"      k       keep all, trash nothing\n"
                  f"      a       keep the best in this and every remaining group\n"
                  f"{Q}  > ",
                  [""] + nums + ["k", "a", "q"])
        if ans == "q":
            return plan, True
        if ans == "k":
            continue
        if ans == "a":
            auto_rest = True
            ans = ""
        keep = g[int(ans) - 1] if ans else g[0]
        if ans:
            keep["chosen"] = True       # picked by number: the user's call, damage or not
        if keep is not g[0]:
            # the chosen file was only compared with the best one; leave alone
            # anything it doesn't itself match rather than delete on second-hand
            # evidence
            rest = [v for v in g if v is not keep and
                    (v is g[0] or match(keep, v) is not None)]
            plan.append((keep, rest))
        else:
            plan.append((g[0], g[1:]))
    return plan, False


def select_clips(groups, root, interactive):
    """Clip groups: the long video always stays; ask which clips to remove."""
    plan, auto_rest = [], not interactive
    for gi, (keep, clips) in enumerate(groups, 1):
        if auto_rest:
            plan.append((keep, clips))
            continue
        sys.stderr.write(f"\n== [clips {gi}/{len(groups)}] {len(clips)} clip"
                         f"{'' if len(clips) == 1 else 's'} cut from one video "
                         f"(reclaim {human(sum(v['size'] for v in clips))})\n"
                         f"  keep  {describe(keep)}\n        {link(keep['path'])}\n")
        for i, v in enumerate(clips, 1):
            sys.stderr.write(f"  [{i}] {describe(v)}   distance {v['dist']:.1f}/63"
                             f"{tags(v)}\n        {link(v['path'])}\n")
        nums = [str(i) for i in range(1, len(clips) + 1)]
        ans = ask(f"  The long video always stays. Trash the clips cut from it?\n"
                  f"      Enter   trash every clip listed\n"
                  f"      1-{len(clips)}     keep that clip, trash the other clips\n"
                  f"      k       keep all clips, trash nothing\n"
                  f"      a       trash the clips in this and every remaining group\n"
                  f"{Q}  > ",
                  [""] + nums + ["k", "a", "q"])
        if ans == "q":
            break
        if ans == "k":
            continue
        if ans == "a":
            auto_rest = True
        rest = [v for i, v in enumerate(clips, 1) if str(i) != ans]
        if rest:
            plan.append((keep, rest))
    return plan
