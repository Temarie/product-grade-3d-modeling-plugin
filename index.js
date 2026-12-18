/**
 * Registers the bundled `product-grade-3d-modeling` skill.
 *
 * The skill body, references, templates, and Python scripts live under `skill/`.
 * Every agent session that can use skills sees the skill in its catalog and can
 * load it on demand; resource paths resolve against the reported base directory.
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'product-grade-3d-modeling'
export const inject = ['skills']

const packageRoot = dirname(fileURLToPath(import.meta.url))
const skillRoot = join(packageRoot, 'skill')
const skillPath = join(skillRoot, 'SKILL.md')

/** Split YAML frontmatter from the Markdown body and read the routing description. */
function parseSkill(raw, path) {
  const frontmatter = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/u.exec(raw)
  if (frontmatter?.[1] === undefined) throw new Error(`product-grade-3d-modeling: ${path} has no YAML frontmatter`)
  const description = /^description:\s*(.+)$/mu.exec(frontmatter[1])?.[1]
  if (description === undefined || description.trim().length === 0) {
    throw new Error(`product-grade-3d-modeling: ${path} has no description`)
  }
  return { description: description.trim(), content: raw.slice(frontmatter[0].length).trim() }
}

export function apply(ctx) {
  let raw
  try {
    raw = readFileSync(skillPath, 'utf8')
  } catch (error) {
    ctx.logger.warn(`product-grade-3d-modeling: skill is unavailable: ${String(error)}`)
    return
  }
  const { description, content } = parseSkill(raw, skillPath)
  ctx.effect(() => ctx.skills.register({
    name: 'product-grade-3d-modeling',
    description,
    content,
    path: skillPath.replaceAll('\\', '/'),
    source: 'bundled',
    provider: 'product-grade-3d-modeling',
    invocation: { modelInvocable: true, userInvocable: true },
    resourceBase: { kind: 'directory', path: skillRoot.replaceAll('\\', '/') },
  }))
}
