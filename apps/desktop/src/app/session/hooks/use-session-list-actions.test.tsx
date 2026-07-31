import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { SessionInfo, SidebarSessionsResponse } from '@/hermes'
import {
  $cronSessions,
  $messagingSessions,
  $sessions,
  $sessionsLoading,
  setCronSessions,
  setMessagingSessions,
  setSessions,
  setSessionsLoading
} from '@/store/session'

import { useSessionListActions } from './use-session-list-actions'

// Sidebar refresh hygiene: a content-identical refresh (turn complete,
// cross-window broadcast, reconnect) must not replace $sessions' array
// identity — that identity is the dependency for every sidebar memo — and
// must not flicker the loading flag over an already-populated list.

const row = (id: string, over: Partial<SessionInfo> = {}): SessionInfo =>
  ({
    ended_at: null,
    id,
    input_tokens: 0,
    is_active: false,
    last_active: 1000,
    message_count: 3,
    model: 'm',
    output_tokens: 0,
    preview: 'hey',
    profile: 'default',
    source: 'desktop',
    started_at: 900,
    title: `Chat ${id}`,
    ...over
  }) as SessionInfo

// Batched sidebar response builder. `refreshSessions` now makes ONE
// listSidebarSessions call that returns all three slices, replacing the three
// separate listAllProfileSessions calls (each of which reopened every profile
// DB) — #66377-adjacent perf work from the desktop audit canvas.
const sidebar = (
  recents: { sessions: SessionInfo[]; profiles_truncated?: Record<string, boolean> },
  cron: SessionInfo[] = [],
  messaging: SessionInfo[] = []
): SidebarSessionsResponse => ({
  recents: { sessions: recents.sessions, profiles_truncated: recents.profiles_truncated },
  cron: { sessions: cron },
  messaging: { sessions: messaging }
})

const listSidebarSessions = vi.fn()
const listAllProfileSessions = vi.fn()

vi.mock('@/hermes', () => ({
  getCronJobs: vi.fn(async () => []),
  listAllProfileSessions: (...args: unknown[]) => listAllProfileSessions(...args),
  listSidebarSessions: (...args: unknown[]) => listSidebarSessions(...args),
  setApiRequestProfile: vi.fn()
}))

// The refresh only reads the optimistic tombstone set; stub it so we don't pull
// the whole projects store (gateway / fs / git) into this hook's test.
const removed = vi.hoisted(() => ({ ids: new Set<string>() }))

vi.mock('@/store/projects', () => ({
  $removedSessionIds: { get: () => removed.ids }
}))

beforeEach(() => {
  listSidebarSessions.mockReset()
  listAllProfileSessions.mockReset()
  removed.ids = new Set()
  setSessions([])
  setCronSessions([])
  setMessagingSessions([])
  setSessionsLoading(false)
})

afterEach(() => {
  setSessions([])
  setCronSessions([])
  setMessagingSessions([])
  setSessionsLoading(false)
})

describe('refreshSessions identity + loading hygiene', () => {
  it('keeps the previous $sessions array when the refresh is content-identical', async () => {
    const rows = [row('a'), row('b')]
    listSidebarSessions.mockResolvedValue(sidebar({ sessions: rows }))

    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    const first = $sessions.get()
    expect(first.map(s => s.id)).toEqual(['a', 'b'])

    // Second refresh returns fresh (but equal) row objects, as the API does.
    listSidebarSessions.mockResolvedValue(sidebar({ sessions: [row('a'), row('b')] }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    expect($sessions.get()).toBe(first)
  })

  it('swaps the array when rows actually changed', async () => {
    listSidebarSessions.mockResolvedValue(sidebar({ sessions: [row('a')] }))
    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    const first = $sessions.get()

    listSidebarSessions.mockResolvedValue(sidebar({ sessions: [row('a', { last_active: 2000, title: 'Renamed' })] }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    expect($sessions.get()).not.toBe(first)
    expect($sessions.get()[0].title).toBe('Renamed')
  })

  it('does not flicker the loading flag over a populated list', async () => {
    listSidebarSessions.mockResolvedValue(sidebar({ sessions: [row('a')] }))
    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    const loadingStates: boolean[] = []
    const off = $sessionsLoading.subscribe(value => loadingStates.push(value))

    await act(async () => {
      await result.current.refreshSessions()
    })

    off()
    // Only the initial subscribe emission — no true/false churn per refresh.
    expect(loadingStates).toEqual([false])
  })

  it('drops rows the user just deleted, even when the backend page still lists them', async () => {
    // A delete RPC is in flight: the row is tombstoned optimistically but the
    // batched refresh still carries it (and a lineage-tip variant). Both must be
    // filtered so the optimistic removal never flashes back.
    removed.ids = new Set(['b', 'root-c'])
    listSidebarSessions.mockResolvedValue(
      sidebar({
        sessions: [row('a'), row('b'), row('c', { _lineage_root_id: 'root-c' } as Partial<SessionInfo>)]
      })
    )

    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    expect($sessions.get().map(s => s.id)).toEqual(['a'])
  })

  it('still shows loading for the initial (empty-list) fetch', async () => {
    listSidebarSessions.mockResolvedValue(sidebar({ sessions: [row('a')] }))
    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    const loadingStates: boolean[] = []
    const off = $sessionsLoading.subscribe(value => loadingStates.push(value))

    await act(async () => {
      await result.current.refreshSessions()
    })

    off()
    expect(loadingStates).toEqual([false, true, false])
  })
})

describe('refreshSessions batches slices into one request', () => {
  it('makes a single sidebar call and distributes recents / cron / messaging', async () => {
    const recents = [row('a'), row('b')]
    const cron = [row('c1', { source: 'cron', title: 'nightly' })]
    const messaging = [row('m1', { source: 'telegram', title: 'tg chat' })]

    listSidebarSessions.mockResolvedValue(sidebar({ sessions: recents }, cron, messaging))

    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    // One batched call, not three separate listAllProfileSessions reads.
    expect(listSidebarSessions).toHaveBeenCalledTimes(1)
    expect(listAllProfileSessions).not.toHaveBeenCalled()

    // Each slice landed in its own store.
    expect($sessions.get().map(s => s.id)).toEqual(['a', 'b'])
    expect($cronSessions.get().map(s => s.id)).toEqual(['c1'])
    expect($messagingSessions.get().map(s => s.id)).toEqual(['m1'])
  })

  it('forwards the active profile scope + section limits to the batched call', async () => {
    listSidebarSessions.mockResolvedValue(sidebar({ sessions: [] }))
    const { result } = renderHook(() => useSessionListActions({ profileScope: 'work' }))

    await act(async () => {
      await result.current.refreshSessions()
    })

    expect(listSidebarSessions).toHaveBeenCalledWith(
      expect.objectContaining({
        recentsProfile: 'work',
        recentsExclude: expect.arrayContaining(['cron']),
        messagingExclude: expect.arrayContaining(['cron'])
      })
    )
  })

  it('scopes the cron-jobs fetch to the active profile (all → unified view)', async () => {
    const { getCronJobs } = await import('@/hermes')
    listSidebarSessions.mockResolvedValue(sidebar({ sessions: [] }))

    const scoped = renderHook(() => useSessionListActions({ profileScope: 'work' }))

    await act(async () => {
      await scoped.result.current.refreshCronJobs()
    })

    expect(getCronJobs).toHaveBeenLastCalledWith('work')

    const unified = renderHook(() => useSessionListActions({ profileScope: '__all__' }))

    await act(async () => {
      await unified.result.current.refreshCronJobs()
    })

    expect(getCronJobs).toHaveBeenLastCalledWith('all')
  })
})

describe('refreshSessions profile-epoch and max-two-pass scheduling', () => {
  it('keeps only B rows when A resolves first after a switch and B is dirtied', async () => {
    const resolvers: Array<(value: SidebarSessionsResponse) => void> = []
    listSidebarSessions.mockImplementation(
      () => new Promise<SidebarSessionsResponse>(resolve => resolvers.push(resolve))
    )

    const hook = renderHook(({ scope }) => useSessionListActions({ profileScope: scope }), {
      initialProps: { scope: 'profile-a' }
    })

    let profileA!: Promise<void>
    let profileB!: Promise<void>
    let profileBTrigger!: Promise<void>

    act(() => {
      profileA = hook.result.current.refreshSessions()
    })
    hook.rerender({ scope: 'profile-b' })
    act(() => {
      profileB = hook.result.current.refreshSessions()
      profileBTrigger = hook.result.current.refreshSessions()
    })

    expect(listSidebarSessions).toHaveBeenCalledTimes(2)
    expect(listSidebarSessions.mock.calls[0][0].recentsProfile).toBe('profile-a')
    expect(listSidebarSessions.mock.calls[1][0].recentsProfile).toBe('profile-b')

    await act(async () => {
      resolvers[0](
        sidebar({
          sessions: [row('a', { profile: 'profile-a' })]
        })
      )
      await profileA
    })

    expect($sessions.get()).toEqual([])
    expect(listSidebarSessions).toHaveBeenCalledTimes(2)

    await act(async () => {
      resolvers[1](
        sidebar({
          sessions: [row('b', { profile: 'profile-b' })]
        })
      )
      await vi.waitFor(() => expect(listSidebarSessions).toHaveBeenCalledTimes(3))
      expect(listSidebarSessions.mock.calls[2][0].recentsProfile).toBe('profile-b')
      resolvers[2](
        sidebar({
          sessions: [row('b2', { profile: 'profile-b' })]
        })
      )
      await Promise.all([profileB, profileBTrigger])
    })

    expect($sessions.get().map(session => session.id)).toEqual(['b2'])
    expect($sessions.get().every(session => session.profile === 'profile-b')).toBe(true)
  })

  it('coalesces every initial-pass trigger into exactly one trailing request', async () => {
    const resolvers: Array<(value: SidebarSessionsResponse) => void> = []
    listSidebarSessions.mockImplementation(
      () => new Promise<SidebarSessionsResponse>(resolve => resolvers.push(resolve))
    )
    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    let initial!: Promise<void>
    let triggerOne!: Promise<void>
    let triggerTwo!: Promise<void>

    act(() => {
      initial = result.current.refreshSessions()
      triggerOne = result.current.refreshSessions()
      triggerTwo = result.current.refreshSessions()
    })
    expect(listSidebarSessions).toHaveBeenCalledTimes(1)

    await act(async () => {
      resolvers[0](sidebar({ sessions: [row('first')] }))
      await vi.waitFor(() => expect(listSidebarSessions).toHaveBeenCalledTimes(2))
      resolvers[1](sidebar({ sessions: [row('trailing')] }))
      await Promise.all([initial, triggerOne, triggerTwo])
    })

    expect(listSidebarSessions).toHaveBeenCalledTimes(2)
    expect($sessions.get().map(session => session.id)).toEqual(['trailing'])
  })

  it('never creates a third request from repeated triggers during trailing', async () => {
    const resolvers: Array<(value: SidebarSessionsResponse) => void> = []
    listSidebarSessions.mockImplementation(
      () => new Promise<SidebarSessionsResponse>(resolve => resolvers.push(resolve))
    )
    const { result } = renderHook(() => useSessionListActions({ profileScope: 'default' }))

    let initial!: Promise<void>
    let dirtyInitial!: Promise<void>

    act(() => {
      initial = result.current.refreshSessions()
      dirtyInitial = result.current.refreshSessions()
    })

    await act(async () => {
      resolvers[0](sidebar({ sessions: [row('first')] }))
      await vi.waitFor(() => expect(listSidebarSessions).toHaveBeenCalledTimes(2))
    })

    let trailingTriggerOne!: Promise<void>
    let trailingTriggerTwo!: Promise<void>
    let trailingTriggerThree!: Promise<void>

    act(() => {
      trailingTriggerOne = result.current.refreshSessions()
      trailingTriggerTwo = result.current.refreshSessions()
      trailingTriggerThree = result.current.refreshSessions()
    })

    await act(async () => {
      resolvers[1](sidebar({ sessions: [row('second')] }))
      await Promise.all([
        initial,
        dirtyInitial,
        trailingTriggerOne,
        trailingTriggerTwo,
        trailingTriggerThree
      ])
    })

    expect(listSidebarSessions).toHaveBeenCalledTimes(2)
    expect($sessions.get().map(session => session.id)).toEqual(['second'])
  })
})
