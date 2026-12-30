import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { buildJsonExport, buildMarkdownExport } from './exportUtils'
import type { HealthInfo, MeetingRecord, SampleFixture } from './types'

const MOCK_HEALTH: HealthInfo = {
  status: 'ok',
  service: 'smartmeet-ai',
  version: '2.0.0',
  provider_mode: 'offline_demo',
  demo_mode: true,
  auth_required: false,
  email_configured: false,
  max_upload_bytes: 5 * 1024 * 1024,
  max_transcript_chars: 12000,
  supported_formats: ['.m4a', '.mp3', '.ogg', '.wav'],
  store_transcript: true,
}

const MOCK_SAMPLE: SampleFixture = {
  id: 'q3-beta-planning',
  title: 'Q3 Closed Beta Planning',
  filename: 'sample_q3_planning.wav',
  content_type: 'audio/wav',
  duration_seconds: 1,
  size_bytes: 16044,
  sha256: '45da3902cbe55f7711285aab1f4a1ac977696a5bf5c4804b74951a8d632b7f9f',
  description: 'Synthetic sample fixture.',
  audio_url: '/api/samples/q3-beta-planning/audio',
}

function makeMeeting(overrides: Partial<MeetingRecord> = {}): MeetingRecord {
  return {
    meeting_id: 'mtg_test_1',
    id: 'mtg_test_1',
    filename: 'sample_q3_planning.wav',
    audio_sha256: MOCK_SAMPLE.sha256,
    audio_size_bytes: 16044,
    audio_format: '.wav',
    duration_seconds: 1,
    transcript: '[00:00] Priya: Welcome to the planning sync.',
    transcript_persisted: true,
    transcript_coverage: {
      total_chars: 43,
      analyzed_chars: 43,
      truncated: false,
      coverage_ratio: 1,
      segments_total: 1,
      segments_analyzed: 1,
      notice: null,
    },
    summary: 'Team aligned on closed beta rollout.',
    action_items: [
      { task: 'Publish rate-limit notes', owner: 'Arjun', due: '2026-07-03', priority: 'HIGH' },
      { task: 'Audit screen-reader labels', owner: null, due: null, priority: 'UNSPECIFIED' },
    ],
    decisions: ['Launch to 20 pilot teams first.'],
    open_questions: ['Which support channel after hours?'],
    transcription_mode: 'fixture_matched_sample',
    extraction_mode: 'deterministic_offline',
    demo_mode: true,
    model_used: 'offline/deterministic-fixture-v1',
    email: { requested: false, status: 'not_requested', recipients: [], error: null },
    created_at: '2026-12-30T12:00:00.000000+00:00',
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('SmartMeet AI App', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    fetchMock.mockReset()
  })

  it('runs the sample meeting flow, shows unknown owners/deadlines, and supports keyboard tabs', async () => {
    const user = userEvent.setup()
    const meeting = makeMeeting()

    fetchMock.mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH)
      if (url.endsWith('/api/samples')) return jsonResponse({ items: [MOCK_SAMPLE] })
      if (url.endsWith('/api/samples/q3-beta-planning/audio')) {
        return new Response(new Uint8Array([82, 73, 70, 70]), {
          status: 200,
          headers: { 'Content-Type': 'audio/wav' },
        })
      }
      if (url.endsWith('/api/meetings/process')) return jsonResponse(meeting)
      return jsonResponse({ error: 'not_found', detail: 'Not found' }, 404)
    })

    render(<App />)

    expect(await screen.findByText(/Offline demonstration mode:/i)).toBeInTheDocument()
    const runBtn = await screen.findByRole('button', { name: /Run sample meeting/i })
    await user.click(runBtn)

    expect(await screen.findByText('Team aligned on closed beta rollout.')).toBeInTheDocument()
    expect(screen.getByText('Arjun')).toBeInTheDocument()
    expect(screen.getByText('2026-07-03')).toBeInTheDocument()
    expect(screen.getAllByText('Not stated').length).toBe(2)

    const overviewTab = screen.getByRole('tab', { name: 'Overview' })
    overviewTab.focus()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'Transcript' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText(/Priya: Welcome to the planning sync\./i)).toBeInTheDocument()
  })

  it('sends explicit send_email multipart flag and handles failure + retry', async () => {
    const user = userEvent.setup()
    let processCalls = 0
    let seenForm: FormData | null = null

    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH)
      if (url.endsWith('/api/samples')) return jsonResponse({ items: [MOCK_SAMPLE] })
      if (url.endsWith('/api/meetings/process')) {
        processCalls += 1
        seenForm = init?.body as FormData
        if (processCalls === 1) {
          return jsonResponse(
            { error: 'provider_unavailable', detail: 'Temporary upstream failure.' },
            502
          )
        }
        return jsonResponse(makeMeeting({ email: { requested: true, status: 'skipped', recipients: ['a@example.com'], error: null } }))
      }
      return jsonResponse({}, 404)
    })

    render(<App />)
    await screen.findByRole('button', { name: /Run sample meeting/i })

    const fileInput = document.getElementById('audio-file-input') as HTMLInputElement
    const file = new File([new Uint8Array([82, 73, 70, 70])], 'demo.wav', { type: 'audio/wav' })
    fireEvent.change(fileInput, { target: { files: [file] } })

    await user.click(screen.getByLabelText(/Email summary after processing/i))
    await user.type(
      screen.getByLabelText(/Recipient email addresses/i),
      'a@example.com'
    )
    await user.click(screen.getByRole('button', { name: 'Process Meeting' }))

    expect(await screen.findByText(/Temporary upstream failure\./i)).toBeInTheDocument()
    expect(seenForm!.get('send_email')).toBe('true')
    expect(seenForm!.get('attendee_emails')).toBe('a@example.com')

    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Team aligned on closed beta rollout.')).toBeInTheDocument()
    expect(screen.getByText('Email: skipped')).toBeInTheDocument()
  })

  it('ignores stale responses from overlapping requests', async () => {
    const user = userEvent.setup()
    let resolveFirst!: (res: Response) => void
    let resolveSecond!: (res: Response) => void
    let callNum = 0

    fetchMock.mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/health')) return Promise.resolve(jsonResponse(MOCK_HEALTH))
      if (url.endsWith('/api/samples')) return Promise.resolve(jsonResponse({ items: [MOCK_SAMPLE] }))
      if (url.endsWith('/api/meetings/process')) {
        callNum += 1
        return new Promise<Response>((resolve) => {
          if (callNum === 1) resolveFirst = resolve
          else resolveSecond = resolve
        })
      }
      return Promise.resolve(jsonResponse({}, 404))
    })

    render(<App />)
    await screen.findByRole('button', { name: /Run sample meeting/i })

    const fileInput = document.getElementById('audio-file-input') as HTMLInputElement
    fireEvent.change(fileInput, {
      target: { files: [new File([new Uint8Array(8)], 'first.wav', { type: 'audio/wav' })] },
    })
    await user.click(screen.getByRole('button', { name: 'Process Meeting' }))

    const form = fileInput.closest('form') as HTMLFormElement
    fireEvent.change(fileInput, {
      target: { files: [new File([new Uint8Array(8)], 'second.wav', { type: 'audio/wav' })] },
    })
    fireEvent.submit(form)

    resolveSecond(jsonResponse(makeMeeting({ meeting_id: 'mtg_new', summary: 'NEW_RESULT' })))
    expect(await screen.findByText('NEW_RESULT')).toBeInTheDocument()

    resolveFirst(jsonResponse(makeMeeting({ meeting_id: 'mtg_old', summary: 'STALE_RESULT' })))
    await waitFor(() => {
      expect(screen.getByText('NEW_RESULT')).toBeInTheDocument()
      expect(screen.queryByText('STALE_RESULT')).not.toBeInTheDocument()
    })
  })

  it('builds truthful Markdown and JSON exports with Not stated for nulls', () => {
    const meeting = makeMeeting()
    const md = buildMarkdownExport(meeting)
    expect(md).toContain('# Meeting Summary — sample_q3_planning.wav')
    expect(md).toContain('| Audit screen-reader labels | Not stated | Not stated | UNSPECIFIED |')
    expect(md).toContain('Demo Mode:** Yes (offline synthetic fixture)')

    const json = JSON.parse(buildJsonExport(meeting)) as MeetingRecord
    expect(json.action_items[1].owner).toBeNull()
    expect(json.action_items[1].due).toBeNull()
  })
})
