import type { User } from './types'

export const MIN_PASSWORD_LENGTH = 10

export function readCookie(cookies: string, name: string): string | null {
  // Pull one value out of a document.cookie string
  for (const part of cookies.split(';')) {
    const [key, ...rest] = part.trim().split('=')
    if (key === name) return decodeURIComponent(rest.join('='))
  }
  return null
}

export function initials(user: Pick<User, 'first_name' | 'last_name' | 'username'>): string {
  const letters = `${user.first_name.trim()[0] ?? ''}${user.last_name.trim()[0] ?? ''}`
  return (letters || user.username.slice(0, 2)).toUpperCase()
}

export function fullName(user: Pick<User, 'first_name' | 'last_name'>): string {
  return `${user.first_name} ${user.last_name}`.trim()
}

// The server is the authority; this only saves a round trip for the obvious mistakes
export function passwordProblem(password: string, confirm: string): string | null {
  if (password.length < MIN_PASSWORD_LENGTH) {
    return `Use at least ${MIN_PASSWORD_LENGTH} characters.`
  }
  if (/^\d+$/.test(password)) return 'A password cannot be only numbers.'
  if (password !== confirm) return 'The two passwords do not match.'
  return null
}

// Texas A&M addresses only: tamu.edu itself or one of its subdomains, as the server checks
export function emailProblem(email: string): string | null {
  const typed = email.trim().toLowerCase()
  if (!/^[^@\s]+@([a-z0-9-]+\.)+[a-z]{2,}$/.test(typed)) {
    return 'Enter your email address, such as netid@tamu.edu.'
  }
  const domain = typed.split('@')[1]
  if (domain !== 'tamu.edu' && !domain.endsWith('.tamu.edu')) {
    return 'Use your Texas A&M email address, one that ends in tamu.edu.'
  }
  return null
}

// A dollar amount typed into a field, or null when it is not a positive amount with at most cents
export function parseDollars(typed: string): number | null {
  const cleaned = typed.trim().replace(/^\$/, '')
  if (!/^\d+(\.\d{1,2})?$/.test(cleaned)) return null
  const value = Number(cleaned)
  return value > 0 ? value : null
}

// What an account's balance becomes when an admin adds to its limit
export function balanceAfter(
  account: { limit_usd: number; remaining_usd: number },
  add: number | null,
): { limit: number; remaining: number } {
  const extra = add ?? 0
  return { limit: account.limit_usd + extra, remaining: account.remaining_usd + extra }
}

export function usernameProblem(username: string): string | null {
  return /^[a-z0-9][a-z0-9._-]{2,31}$/i.test(username.trim())
    ? null
    : 'Use your TAMU username: 3 to 32 letters or numbers.'
}

export function formatUsd(value: number): string {
  return value > 0 && value < 0.01 ? '<$0.01' : `$${value.toFixed(2)}`
}

// How much of the usage limit is used or held for running runs, as a whole percent from 0 to 100
export function limitUsedPercent(limit: number, remaining: number): number {
  if (limit <= 0) return 100
  return Math.min(100, Math.max(0, Math.round(((limit - remaining) / limit) * 100)))
}
