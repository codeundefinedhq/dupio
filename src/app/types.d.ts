// The shapes the scanner writes and the app reads (docs/architecture.md, "Report
// Format"), and the window.api bridge src/app/preload.ts exposes. Checked by `npm run typecheck`.

/** A copy suggested for removal from a similar group. */
interface Removal {
  path: string
  distance: number
  mirrored: boolean
  cropped: boolean
  sharper: boolean
  clip_at: [number, number] | null
  /** in a group of videos sharing footage: [start, end] on its timeline, in seconds */
  place: [number, number] | null
  sound: number | null
  /** null for a copy never checked */
  damage: string | null
  size: number
  info: string
  /** a merged group's part: what the merged video does not hold of it (HDR, surround
   * sound); empty: it holds all of it, and the part is ticked for the Trash */
  lost?: string[]
}

interface ExactGroup {
  kind: "exact"
  keep: string[]
  remove: string[]
  size: number
  count: number
  reclaimable: number
}

interface SimilarGroup {
  kind: "similar"
  media: "video" | "image"
  /** every copy stays: a sharper clip, or (with overlap) videos sharing footage */
  hold: boolean
  overlap: boolean
  /** a merged video (keep) and the parts it was made from, all kept until ticked */
  merged: boolean
  keep: string
  keep_info: string
  keep_size: number
  keep_damage: string | null
  keep_checked: boolean
  /** the kept video's [start, end] on the shared-footage timeline; null outside such groups */
  keep_place: [number, number] | null
  remove: Removal[]
  reclaimable: number
}

type Group = ExactGroup | SimilarGroup

/** The settings a scan ran with; sort, thr and sure as last set. */
type UiSettings = Record<string, string | boolean>

interface Folds {
  all: boolean
  /** group numbers folded away from `all` */
  flip: number[]
}

interface Report {
  root: string
  files_scanned: number
  groups: Group[]
  reclaimable_bytes: number
  ui?: UiSettings
  ticks?: Record<string, boolean>
  folds?: Folds
}

/** What stays and what goes to the Trash in one group. */
interface Split {
  keep: string[]
  remove: string[]
}

/** What saveChoices stores in the report. */
interface Choices {
  ticks: Record<string, boolean>
  view: UiSettings
  folds: Folds
}

type ScanResult = { report: Report | null } | { cancelled: true } | { error: string }
type SavedResult = { none: true } | { fresh: true } | { report: Report; missing: string[] } | { error: string } | Record<string, never>

interface Progress {
  phase: string
  n: number
  total: number
  file: string
  /** the scan's main step (1-based) of `steps`; 0 of 0 before the first and in the Trash step */
  step: number
  steps: number
}

type MergeResult =
  | {
      report?: Report
      missing?: string[]
      /** the groups merged, numbered from 0 */
      merged: number[]
      failed: { group: number; why: string }[]
      cancelled: boolean
    }
  | { error: string }

/** what merging one group would make (merge.py preview_group): seconds of the merged video */
interface MergePreview {
  group: number
  out: string
  w: number
  h: number
  fps: number
  sound: boolean
  /** the merged video is HDR of this kind (a part used is HDR); null: SDR */
  hdr: "PQ" | "HLG" | null
  /** 10-bit colour (HDR, or a part used is 10-bit) */
  deep: boolean
  /** its sound: the widest any part used has; null: no sound */
  layout: "stereo" | "5.1" | "7.1" | null
  length: number
  used: { part: number; from: number; to: number }[]
  parts: {
    path: string
    start: number
    end: number
    w: number
    h: number
    audio: boolean
    flipped: boolean
    hdr: "PQ" | "HLG" | null
    /** why every frame of it was not proven sound; such a part is left out */
    damage: string | null
  }[]
}

/** group number (from 0) → the folder its merged video goes into; a group left out: beside its first part */
type Into = Record<number, string>

interface Api {
  /** Node's process.platform: darwin, linux or win32 */
  platform: string
  pick(): Promise<string | null>
  scan(root: string, flags: string[], settings: UiSettings): Promise<ScanResult>
  cancel(): Promise<void>
  /** every group's final split, by group number (edit_plan.py applies it to the plan);
   * `report`: the results without the trashed files, absent when they need a rescan */
  del(choice: Record<number, Split>): Promise<{ ok: true; report?: Report; missing?: string[] } | { error: string }>
  /** joins each listed overlap group (numbers from 0) into one video; `report`: the
   * results as saved after it, also after a Cancel (finished merges stay) */
  merge(groups: number[], into: Into): Promise<MergeResult>
  /** what merge() would make of each group, nothing written; groups numbered from 1 in the answer */
  mergePreview(
    groups: number[],
    into: Into,
  ): Promise<{ groups: MergePreview[]; failed: { group: number; why: string; folder: boolean }[] } | { error: string }>
  reveal(p: string): Promise<void>
  saveChoices(c: Choices): Promise<void>
  saved(root: string): Promise<SavedResult>
  open(p: string): Promise<string>
  copy(t: string): Promise<void>
  thumb(p: string): Promise<string | null>
  onLog(f: (lines: string[]) => void): void
  onProgress(f: (p: Progress) => void): void
  /** groups that are final before the scan ends, in report order: a preview */
  onGroups(f: (groups: Group[]) => void): void
}

/** the bridge src/app/preload.ts exposes to the page */
declare var api: Api
