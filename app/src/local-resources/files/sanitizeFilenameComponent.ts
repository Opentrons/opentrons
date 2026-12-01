/**
 * Keep letters, digits, hyphens, and underscores. Replace everything else
 * with `_`, matching robot-server `sanitize_filename_component`.
 */
export function sanitizeFilenameComponent(input: string): string {
  return Array.from(input)
    .map(char => (/^[0-9A-Za-z_-]$/.test(char) ? char : '_'))
    .join('')
}
