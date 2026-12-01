import { describe, expect, it } from 'vitest'
import { safeHttpUrl } from './incidents.js'

describe('safeHttpUrl', () => {
  it('allows only http and https links', () => {
    expect(safeHttpUrl('https://runbooks.example/cart')).toBe('https://runbooks.example/cart')
    expect(safeHttpUrl('javascript:alert(1)')).toBeNull()
    expect(safeHttpUrl('data:text/html,x')).toBeNull()
    expect(safeHttpUrl('not a url')).toBeNull()
    expect(safeHttpUrl(undefined)).toBeNull()
  })
})
