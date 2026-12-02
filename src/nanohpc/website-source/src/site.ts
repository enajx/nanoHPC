/**
 * Settings of this cluster, read from `site.json` next to index.html when the page loads, so one build serves
 * any cluster. The deploy writes the file from cluster.yml. This is the contract with the deploy side; keep it
 * exactly:
 *
 *   {
 *     "cluster_name": str,          // shown as the brand and page title, and used as the SSH host alias
 *     "logo": str | null,           // relative URL of the logo next to index.html, such as "logo.png";
 *                                   // null shows a small generic mark
 *     "login_address": str,         // host name users SSH to
 *     "login_note": str             // the other front nodes (login nodes) and whether they share /home; "" if none
 *     "tailscale_note": str         // optional; how to connect through the cluster's Tailscale network
 *     "home_quota_soft_gb": int,    // per-user /home notice threshold
 *     "home_quota_hard_gb": int,
 *     "scratch_cleanup_days": int   // staged scratch data unused this long is deleted
 *     "interactive_machine_rule": str // configured placement rule, empty when unset
 *     "cpu_job_rule": str           // optional; where jobs without a GPU run (the CPU track), empty without one
 *     "fairshare_rule": str         // optional; what fair share counts and its half-life, for the Cluster policy page
 *     "priority_rule": str          // the short-job bonus and waiting-time sentences of the Cluster policy page
 *     "resubmit_rule": str          // the FAQ answer on cancelling and resubmitting a job
 *     "faq": [{"question": str, "answer": str}] // optional; the administrator's own FAQ entries
 *     "security": bool              // optional; true when CrowdSec is on: the Security page is in the menu
 *     "demo": bool                    // optional; generated sample site only
 *   }
 *
 * Monitor mode instead uses {"mode":"monitor", "cluster_name", "logo", "login_address", "users", "security"?}.
 * Partitions, policies, and limits are not here: they come from data/status.json in Slurm mode.
 */
export type SiteSettings = {
  mode?: never
  cluster_name: string
  logo: string | null
  login_address: string
  login_note?: string
  tailscale_note?: string
  home_quota_soft_gb: number
  home_quota_hard_gb: number
  scratch_cleanup_days: number
  interactive_machine_rule?: string
  cpu_job_rule?: string
  fairshare_rule?: string
  priority_rule: string
  resubmit_rule: string
  faq?: SiteFaqEntry[]
  security?: boolean
  demo?: boolean
}

/** One of the administrator's own FAQ entries from cluster.yml; a blank line in the answer starts a new paragraph. */
export type SiteFaqEntry = { question: string; answer: string }

export type MonitorSiteSettings = {
  mode: 'monitor'
  cluster_name: string
  logo: string | null
  login_address: string
  users: string[]
  security?: boolean
}

export type LoadedSiteSettings = SiteSettings | MonitorSiteSettings

const settingNames = ['cluster_name', 'logo', 'login_address', 'login_note', 'tailscale_note', 'home_quota_soft_gb', 'home_quota_hard_gb', 'scratch_cleanup_days', 'interactive_machine_rule', 'cpu_job_rule', 'fairshare_rule', 'priority_rule', 'resubmit_rule', 'faq', 'security', 'demo']
const requiredNames = settingNames.filter(name => name !== 'demo' && name !== 'interactive_machine_rule' && name !== 'cpu_job_rule' && name !== 'fairshare_rule' && name !== 'faq' && name !== 'login_note' && name !== 'tailscale_note' && name !== 'security')

/** Check site.json's content against the contract above and name the first problem. */
export function checkSiteSettings(value: unknown): LoadedSiteSettings {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error('site.json must hold an object')
  const settings = value as Record<string, unknown>
  if (settings.mode === 'monitor') {
    const allowed = ['mode', 'cluster_name', 'logo', 'login_address', 'users', 'security']
    const unknown = Object.keys(settings).filter(name => !allowed.includes(name))
    const missing = allowed.filter(name => name !== 'security' && !(name in settings))
    if (unknown.length || missing.length) throw new Error(`site.json: unknown settings [${unknown.join(', ')}], missing settings [${missing.join(', ')}]`)
    for (const name of ['cluster_name', 'login_address']) {
      if (typeof settings[name] !== 'string' || !settings[name]) throw new Error(`site.json: ${name} must be a non-empty string`)
    }
    if (!Array.isArray(settings.users) || !settings.users.every(user => typeof user === 'string' && user.length > 0)) {
      throw new Error('site.json: users must be a list of login names')
    }
    if (settings.security !== undefined && typeof settings.security !== 'boolean') throw new Error('site.json: security must be a boolean')
    if (settings.logo !== null && (typeof settings.logo !== 'string' || !settings.logo || settings.logo.startsWith('/') || settings.logo.includes(':'))) {
      throw new Error('site.json: logo must be null or a relative URL such as "logo.png"')
    }
    return settings as MonitorSiteSettings
  }
  const names = Object.keys(settings)
  const unknown = names.filter(name => !settingNames.includes(name))
  const missing = requiredNames.filter(name => !names.includes(name))
  if (unknown.length || missing.length) throw new Error(`site.json: unknown settings [${unknown.join(', ')}], missing settings [${missing.join(', ')}]`)
  for (const name of ['cluster_name', 'login_address', 'priority_rule', 'resubmit_rule']) {
    if (typeof settings[name] !== 'string' || !settings[name]) throw new Error(`site.json: ${name} must be a non-empty string`)
  }
  for (const name of ['home_quota_soft_gb', 'home_quota_hard_gb', 'scratch_cleanup_days']) {
    if (!Number.isInteger(settings[name])) throw new Error(`site.json: ${name} must be a whole number`)
  }
  if (settings.interactive_machine_rule !== undefined && typeof settings.interactive_machine_rule !== 'string') throw new Error('site.json: interactive_machine_rule must be text')
  if (settings.cpu_job_rule !== undefined && typeof settings.cpu_job_rule !== 'string') throw new Error('site.json: cpu_job_rule must be text')
  if (settings.fairshare_rule !== undefined && typeof settings.fairshare_rule !== 'string') throw new Error('site.json: fairshare_rule must be text')
  if (settings.login_note !== undefined && typeof settings.login_note !== 'string') throw new Error('site.json: login_note must be text')
  if (settings.tailscale_note !== undefined && typeof settings.tailscale_note !== 'string') throw new Error('site.json: tailscale_note must be text')
  if (settings.faq !== undefined && !(Array.isArray(settings.faq) && settings.faq.every(isFaqEntry))) throw new Error('site.json: faq must be a list of {question, answer} texts')
  if (settings.demo !== undefined && typeof settings.demo !== 'boolean') throw new Error('site.json: demo must be a boolean')
  if (settings.security !== undefined && typeof settings.security !== 'boolean') throw new Error('site.json: security must be a boolean')
  const logo = settings.logo
  // A relative URL keeps the logo under the site's own path.
  if (logo !== null && (typeof logo !== 'string' || !logo || logo.startsWith('/') || logo.includes(':'))) {
    throw new Error('site.json: logo must be null or a relative URL such as "logo.png"')
  }
  return settings as SiteSettings
}

/** True for an object with exactly a non-empty question and answer text. */
function isFaqEntry(value: unknown): boolean {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const entry = value as Record<string, unknown>
  return Object.keys(entry).length === 2 && typeof entry.question === 'string' && entry.question.trim() !== '' && typeof entry.answer === 'string' && entry.answer.trim() !== ''
}

/** Load and check site.json from the page's own folder. */
export async function loadSiteSettings(): Promise<LoadedSiteSettings> {
  const response = await fetch('site.json', { cache: 'no-store' })
  if (!response.ok) throw new Error(`site.json could not be loaded (HTTP ${response.status})`)
  return checkSiteSettings(await response.json())
}
