export interface HealthInfo {
  status: string
  service: string
  version: string
  provider_mode: string
  demo_mode: boolean
  auth_required: boolean
  email_configured: boolean
  max_upload_bytes: number
  max_transcript_chars: number
  supported_formats: string[]
  store_transcript: boolean
}

export interface SampleFixture {
  id: string
  title: string
  filename: string
  content_type: string
  duration_seconds: number
  size_bytes: number
  sha256: string
  description: string
  audio_url: string
}

export interface ActionItem {
  task: string
  owner: string | null
  due: string | null
  priority: 'HIGH' | 'MEDIUM' | 'LOW' | 'UNSPECIFIED'
}

export interface TranscriptCoverage {
  total_chars: number
  analyzed_chars: number
  truncated: boolean
  coverage_ratio: number
  segments_total: number
  segments_analyzed: number
  notice: string | null
}

export interface EmailOutcome {
  requested: boolean
  status: 'not_requested' | 'sent' | 'skipped' | 'failed' | 'pending'
  recipients: string[]
  error: string | null
}

export interface MeetingRecord {
  meeting_id: string
  id: string
  filename: string
  audio_sha256: string
  audio_size_bytes: number
  audio_format: string
  duration_seconds: number | null
  transcript?: string | null
  transcript_persisted?: boolean
  transcript_coverage: TranscriptCoverage
  summary: string
  action_items: ActionItem[]
  decisions: string[]
  open_questions: string[]
  transcription_mode: string
  extraction_mode: string
  demo_mode: boolean
  model_used: string
  email: EmailOutcome
  created_at: string
}

export interface PaginatedMeetings {
  items: MeetingRecord[]
  total: number
  limit: number
  offset: number
  has_more: boolean
  next_offset: number | null
}

export interface ApiErrorPayload {
  error?: string
  detail?: string
}
