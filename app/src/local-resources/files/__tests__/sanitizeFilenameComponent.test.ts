import { describe, expect, it } from 'vitest'

import { sanitizeFilenameComponent } from '../sanitizeFilenameComponent'

describe('sanitizeFilenameComponent', () => {
  it('replaces characters that are unsafe in a filename', () => {
    expect(sanitizeFilenameComponent('Test Protocol!')).toBe('Test_Protocol_')
    expect(sanitizeFilenameComponent('a/b\\c:d*e?f"g<h>i|j')).toBe(
      'a_b_c_d_e_f_g_h_i_j'
    )
  })

  it('keeps letters, digits, hyphens, and underscores', () => {
    expect(sanitizeFilenameComponent('pcrprep-standard_v2')).toBe(
      'pcrprep-standard_v2'
    )
  })
})
