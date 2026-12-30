import type {
  ApiErrorPayload,
  HealthInfo,
  MeetingRecord,
  PaginatedMeetings,
  SampleFixture,
} from './types'

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').trim()
export const API_BASE = RAW_BASE.replace(/\/+$/, '')

export class ApiRequestError extends Error {
  readonly status: number
  readonly code: string

  constructor(message: string, status: number, code: string) {
    super(message)
    this.name = 'ApiRequestError'
    this.status = status
    this.code = code
  }
}

function buildUrl(path: string): string {
  return `${API_BASE}${path}`
}

function buildHeaders(apiKey?: string): HeadersInit {
  const headers: Record<string, string> = {}
  const trimmed = apiKey?.trim()
  if (trimmed) {
    headers['X-API-Key'] = trimmed
  }
  return headers
}

async function parseError(res: Response): Promise<ApiRequestError> {
  let message = `Request failed (${res.status}).`
  let code = 'request_failed'
  try {
    const body = (await res.json()) as ApiErrorPayload
    if (body.detail) message = body.detail
    if (body.error) code = body.error
  } catch {
    // Non-JSON error body
  }
  return new ApiRequestError(message, res.status, code)
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthInfo> {
  const res = await fetch(buildUrl('/health'), { signal })
  if (!res.ok) throw await parseError(res)
  return (await res.json()) as HealthInfo
}

export async function fetchSamples(apiKey?: string, signal?: AbortSignal): Promise<SampleFixture[]> {
  const res = await fetch(buildUrl('/api/samples'), {
    headers: buildHeaders(apiKey),
    signal,
  })
  if (!res.ok) throw await parseError(res)
  const data = (await res.json()) as { items: SampleFixture[] }
  return data.items
}

export async function fetchSampleAudioFile(
  sample: SampleFixture,
  apiKey?: string,
  signal?: AbortSignal
): Promise<File> {
  const res = await fetch(buildUrl(sample.audio_url), {
    headers: buildHeaders(apiKey),
    signal,
  })
  if (!res.ok) throw await parseError(res)
  const blob = await res.blob()
  return new File([blob], sample.filename, { type: sample.content_type })
}

export async function processMeetingAudio(params: {
  file: File
  attendeeEmails: string
  sendEmail: boolean
  apiKey?: string
  signal?: AbortSignal
}): Promise<MeetingRecord> {
  const form = new FormData()
  form.append('audio', params.file)
  form.append('attendee_emails', params.attendeeEmails)
  form.append('send_email', params.sendEmail ? 'true' : 'false')

  const res = await fetch(buildUrl('/api/meetings/process'), {
    method: 'POST',
    headers: buildHeaders(params.apiKey),
    body: form,
    signal: params.signal,
  })
  if (!res.ok) throw await parseError(res)
  return (await res.json()) as MeetingRecord
}

export async function fetchMeetings(
  apiKey?: string,
  signal?: AbortSignal
): Promise<PaginatedMeetings> {
  const res = await fetch(buildUrl('/api/meetings/?limit=25&offset=0'), {
    headers: buildHeaders(apiKey),
    signal,
  })
  if (!res.ok) throw await parseError(res)
  return (await res.json()) as PaginatedMeetings
}

export async function fetchMeetingById(
  meetingId: string,
  apiKey?: string,
  signal?: AbortSignal
): Promise<MeetingRecord> {
  const res = await fetch(buildUrl(`/api/meetings/${encodeURIComponent(meetingId)}`), {
    headers: buildHeaders(apiKey),
    signal,
  })
  if (!res.ok) throw await parseError(res)
  return (await res.json()) as MeetingRecord
}

export async function deleteMeetingById(
  meetingId: string,
  apiKey?: string
): Promise<void> {
  const res = await fetch(buildUrl(`/api/meetings/${encodeURIComponent(meetingId)}`), {
    method: 'DELETE',
    headers: buildHeaders(apiKey),
  })
  if (!res.ok) throw await parseError(res)
}
