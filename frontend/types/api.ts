export interface StreamCheckResponse {
  hash: string
  cached: boolean
  head_ready: boolean
  path: string
  size: number
  mime: string
}

export interface TorrentStatus {
  hash: string
  name?: string
  work_code?: string
  ready: boolean
  cached: boolean
  head_ready: boolean
  peers: number
  progress: number
  download_rate: number
  upload_rate: number
  video_file?: string
  video_size: number
  local_size: number
  mime: string
  state: string
  verified_pieces: number
  quality: string
  piece_segments: [number, number, number][]
  /** Hash-check progress 0-100 while state is checking_*; 0 otherwise. */
  check_progress?: number
}

export interface CacheMetrics {
  total: number
  completed: number
  downloading: number
  used_bytes: number
  used_human: string
  max_bytes: number
  max_human: string
}

export interface Title {
  code: string
  title?: string
  date?: string
  release_date_sort?: string
  discovered_at?: string
  resolution?: string
  cover_url?: string
  cover_thumb_url?: string
  cover_mid_url?: string
  cover_w?: number
  cover_h?: number
  /** BitTorrent info-hash (40 hex). /api/stars ships this instead of the full
   *  magnet URI; fetch `GET /api/stars/titles/{code}/magnet` for the full URI
   *  (copy-magnet), which is the only action that needs trackers/dn. */
  btih?: string
  /** Only present on search results and on-demand magnet fetches. */
  magnet?: string
  magnet_status?: string
  number?: number
  user_liked?: boolean
  /** Replay previews only: released after the star was deleted. */
  is_new?: boolean
}

export interface XPost {
  id: string
  text: string
  url: string
  /** UTC ISO-8601, e.g. 2026-10-16T05:00:00Z */
  posted_at: string | null
  /** pbs.twimg.com "small" variants, at most 4 */
  media: string[]
  stats: { replies?: number; reposts?: number; likes?: number; views?: number }
  pinned: boolean
  /** Status author; differs from the profile handle on reposts */
  author: string
  /** English rendering supplied by the injecting agent; shown over `text` */
  en: string
}

/** Injected X binding. handle null + checked_at = checked, no account. */
export interface XProfile {
  handle: string | null
  name: string
  avatar: string
  checked_at: string | null
  posts: XPost[]
}

/**
 * Pornographic creator: an adult-content X account the owner follows (not a library star).
 * Injected by the external bot through POST /api/social/x/creators; keeps the
 * newest 10 posts. Shown as its own group in the X overlay.
 */
export interface CreatorProfile {
  handle: string
  name: string
  avatar: string
  checked_at: string | null
  posts: XPost[]
}

export interface CreatorInjectResult {
  handle: string | null
  ok: boolean
  posts?: number
  received?: number
  error?: string
}

export interface XInjectResult {
  star: string | null
  name?: string
  ok: boolean
  handle?: string | null
  posts?: number
  received?: number
  error?: string
}

export interface StarProfile {
  birth_year?: number | null
  height_cm?: number | null
  cup?: string | null
  measurements?: string | null
  debut_year?: number | null
  /** Optional explicit palette id override (e.g. 'crimson-velvet', 'sapphire-dusk'). */
  style?: string | null
  bio?: string | null
}

export interface Star {
  name: string
  jp?: string
  handle?: string
  code: string
  type?: string
  note?: string
  number?: number
  titles: Title[]
  /** UTC ISO-8601. When this star was followed (`stars.created_at`). */
  added_at?: string | null
  /** Optional persona metadata driving her chromatic aura (age, height, body, career). */
  profile?: StarProfile | null
  x?: XProfile | null
}

export interface SearchResultStar {
  name: string
  url: string
  /** Library code when already followed — lets the UI jump to her shelf. */
  code?: string
  followed: boolean
}

export interface SearchResultActress extends SearchResultStar {
  image?: string
}

export interface SearchResultMagnet {
  magnet: string
  resolution?: string
  size?: string
  seeds?: number
  is_hd?: boolean
}

export interface SearchResultItem {
  code: string
  title?: string
  release_date?: string
  views?: number
  likes?: number
  cover_url?: string
  resolution?: string
  size?: string
  seeds?: number
  in_library: boolean
  source?: 'ijav' | 'sukebei'
  stars: SearchResultStar[]
  magnets?: SearchResultMagnet[]
}

export interface SearchResponse {
  query: string
  count: number
  items: SearchResultItem[]
  actresses?: SearchResultActress[]
}

export interface PlayDirectResponse {
  hash: string
  name: string
  status: string
  ready: boolean
  peers: number
  progress: number
}

export interface RecentPlay {
  hash: string
  name: string
  /** Bytes currently on disk for this torrent. */
  size_on_disk: number
  /** Epoch seconds; list is sorted newest first. */
  mtime: number
}

export interface FilesConfigResponse {
  /** Same-origin path prefix of the ostore service, e.g. "/ostore". */
  base_url: string
  token: string
}

export interface OstoreEntry {
  name: string
  path: string
  type: 'file' | 'dir'
  size: number
  /** Epoch seconds. */
  mtime: number
}

export interface OstoreListResponse {
  path: string
  /** Dirs first, then files, each name-sorted. */
  entries: OstoreEntry[]
}

export interface FileVaultItem {
  path: string
  kind: 'file' | 'dir'
  kdf_salt: string
  created_at?: string
}

export interface FileVaultUnlockResponse {
  ok: boolean
  path: string
  kind: 'file' | 'dir'
  kdf_salt: string
}

export interface DeletedStarItem {
  id: number
  code: string
  name: string
  jp?: string
  handle?: string
  star_page_url?: string
  profile?: StarProfile | null
  titles_count: number
  cover_url?: string | null
  deleted_at: string | null
  restored_at: string | null
  already_followed?: boolean
  delete_count?: number
  sibling_codes?: string[]
}

export interface DeletedStarWork {
  code: string
  title: string
  date: string
  cover_url: string | null
  magnet: string
  resolution: string
  /** Released after this star was deleted (synced newest-first preview). */
  is_new?: boolean
}

export interface TitleComment {
  id: number
  code: string
  star_code?: string | null
  content: string
  color?: string | null
  created_at: string | null
}
