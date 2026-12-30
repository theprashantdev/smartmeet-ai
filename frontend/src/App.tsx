import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiRequestError,
  deleteMeetingById,
  fetchHealth,
  fetchMeetingById,
  fetchMeetings,
  fetchSampleAudioFile,
  fetchSamples,
  processMeetingAudio,
} from './api'
import {
  buildJsonExport,
  buildMarkdownExport,
  safeExportBasename,
  triggerFileDownload,
} from './exportUtils'
import type { HealthInfo, MeetingRecord, SampleFixture } from './types'

type NavView = 'workspace' | 'history'
type ResultTab = 'overview' | 'transcript'

const SUPPORTED_EXTENSIONS = ['.wav', '.mp3', '.m4a', '.ogg']
const DEFAULT_MAX_BYTES = 5 * 1024 * 1024

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}

function formatDateTime(iso: string): string {
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return iso
  return parsed.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function validateSelectedFile(file: File, maxBytes: number): string | null {
  const lower = file.name.toLowerCase()
  const hasValidExt = SUPPORTED_EXTENSIONS.some((ext) => lower.endsWith(ext))
  if (!hasValidExt) {
    return `Unsupported file type. Choose one of: ${SUPPORTED_EXTENSIONS.join(', ')}.`
  }
  if (file.size === 0) {
    return 'The selected audio file is empty.'
  }
  if (file.size > maxBytes) {
    return `File exceeds the server limit of ${formatBytes(maxBytes)}.`
  }
  return null
}

function validateEmailsInput(raw: string): string | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const pattern = /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$/
  for (const part of trimmed.split(',')) {
    const addr = part.trim()
    if (addr && !pattern.test(addr)) {
      return `Invalid email address: ${addr}`
    }
  }
  return null
}

export default function App() {
  const [view, setView] = useState<NavView>('workspace')
  const [health, setHealth] = useState<HealthInfo | null>(null)
  const [healthError, setHealthError] = useState<string>('')
  const [samples, setSamples] = useState<SampleFixture[]>([])
  const [apiKey, setApiKey] = useState<string>('')

  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const [attendeeEmails, setAttendeeEmails] = useState('')
  const [sendEmail, setSendEmail] = useState(false)
  const [validationError, setValidationError] = useState('')

  const [processing, setProcessing] = useState(false)
  const [statusMessage, setStatusMessage] = useState('')
  const [processError, setProcessError] = useState<{ message: string; code?: string } | null>(null)
  const [lastAttempt, setLastAttempt] = useState<{ kind: 'file' | 'sample'; sample?: SampleFixture } | null>(null)

  const [result, setResult] = useState<MeetingRecord | null>(null)
  const [activeTab, setActiveTab] = useState<ResultTab>('overview')
  const [copyFeedback, setCopyFeedback] = useState('')

  const [meetings, setMeetings] = useState<MeetingRecord[]>([])
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState('')
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const requestIdRef = useRef<number>(0)
  const overviewTabRef = useRef<HTMLButtonElement | null>(null)
  const transcriptTabRef = useRef<HTMLButtonElement | null>(null)

  const maxUploadBytes = health?.max_upload_bytes ?? DEFAULT_MAX_BYTES
  const allowedFormats = health?.supported_formats ?? SUPPORTED_EXTENSIONS

  useEffect(() => {
    const controller = new AbortController()
    fetchHealth(controller.signal)
      .then((info) => {
        setHealth(info)
        setHealthError('')
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        setHealthError(
          err instanceof Error
            ? `Unable to reach backend service: ${err.message}`
            : 'Unable to reach backend service.'
        )
      })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (!health) return
    if (health.auth_required && !apiKey.trim()) {
      setSamples([])
      return
    }
    const controller = new AbortController()
    fetchSamples(apiKey, controller.signal)
      .then((items) => setSamples(items))
      .catch(() => {
        if (!controller.signal.aborted) setSamples([])
      })
    return () => controller.abort()
  }, [health, apiKey])

  const loadHistory = useCallback(async () => {
    setHistoryLoading(true)
    setHistoryError('')
    try {
      const data = await fetchMeetings(apiKey)
      setMeetings(data.items)
    } catch (err: unknown) {
      setHistoryError(err instanceof Error ? err.message : 'Failed to load meetings.')
    } finally {
      setHistoryLoading(false)
    }
  }, [apiKey])

  useEffect(() => {
    if (view === 'history') {
      void loadHistory()
    }
  }, [view, loadHistory])

  const executeUpload = useCallback(
    async (file: File, meta: { kind: 'file' | 'sample'; sample?: SampleFixture }) => {
      const fileErr = validateSelectedFile(file, maxUploadBytes)
      if (fileErr) {
        setValidationError(fileErr)
        return
      }
      if (sendEmail) {
        const emailErr = validateEmailsInput(attendeeEmails)
        if (emailErr) {
          setValidationError(emailErr)
          return
        }
        if (!attendeeEmails.trim()) {
          setValidationError('Enter at least one recipient email or uncheck email delivery.')
          return
        }
      }

      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      const currentReqId = ++requestIdRef.current

      setValidationError('')
      setProcessError(null)
      setCopyFeedback('')
      setLastAttempt(meta)
      setProcessing(true)
      setStatusMessage(
        meta.kind === 'sample'
          ? 'Uploading bundled sample audio and extracting structured notes…'
          : 'Uploading audio, validating format, and processing…'
      )

      try {
        const record = await processMeetingAudio({
          file,
          attendeeEmails,
          sendEmail,
          apiKey,
          signal: controller.signal,
        })
        if (currentReqId !== requestIdRef.current) return
        setResult(record)
        setActiveTab('overview')
        setStatusMessage('Completed.')
      } catch (err: unknown) {
        if (currentReqId !== requestIdRef.current) return
        if (err instanceof DOMException && err.name === 'AbortError') {
          setStatusMessage('Cancelled.')
          return
        }
        if (err instanceof ApiRequestError) {
          setProcessError({ message: err.message, code: err.code })
        } else {
          setProcessError({
            message: err instanceof Error ? err.message : 'Meeting processing failed.',
          })
        }
        setStatusMessage('')
      } finally {
        if (currentReqId === requestIdRef.current) {
          setProcessing(false)
        }
      }
    },
    [apiKey, attendeeEmails, maxUploadBytes, sendEmail]
  )

  const handleFileChange = (file: File | null) => {
    setValidationError('')
    setProcessError(null)
    if (!file) {
      setSelectedFile(null)
      return
    }
    const err = validateSelectedFile(file, maxUploadBytes)
    if (err) {
      setSelectedFile(null)
      setValidationError(err)
      return
    }
    setSelectedFile(file)
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedFile) {
      setValidationError('Choose a supported audio file or run the sample meeting.')
      return
    }
    await executeUpload(selectedFile, { kind: 'file' })
  }

  const handleRunSample = async (sample: SampleFixture) => {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    const currentReqId = ++requestIdRef.current

    setValidationError('')
    setProcessError(null)
    setLastAttempt({ kind: 'sample', sample })
    setProcessing(true)
    setStatusMessage('Loading bundled sample audio…')

    try {
      const file = await fetchSampleAudioFile(sample, apiKey, controller.signal)
      if (currentReqId !== requestIdRef.current) return
      setSelectedFile(file)
      // Hand off to executeUpload (which assigns the next request ID).
      setProcessing(false)
      await executeUpload(file, { kind: 'sample', sample })
    } catch (err: unknown) {
      if (currentReqId !== requestIdRef.current) return
      if (err instanceof DOMException && err.name === 'AbortError') return
      setProcessing(false)
      setStatusMessage('')
      setProcessError({
        message: err instanceof Error ? err.message : 'Failed to load sample audio.',
      })
    }
  }

  const handleRetry = () => {
    if (!lastAttempt) return
    if (lastAttempt.kind === 'sample' && lastAttempt.sample) {
      void handleRunSample(lastAttempt.sample)
    } else if (selectedFile) {
      void executeUpload(selectedFile, { kind: 'file' })
    }
  }

  const handleCancel = () => {
    abortRef.current?.abort()
    requestIdRef.current += 1
    setProcessing(false)
    setStatusMessage('Processing cancelled.')
  }

  const handleOpenSavedMeeting = async (id: string) => {
    setHistoryError('')
    const currentReqId = ++requestIdRef.current
    try {
      const rec = await fetchMeetingById(id, apiKey)
      if (currentReqId !== requestIdRef.current) return
      setResult(rec)
      setActiveTab('overview')
      setView('workspace')
    } catch (err: unknown) {
      setHistoryError(err instanceof Error ? err.message : 'Could not open meeting record.')
    }
  }

  const handleDeleteMeeting = async (id: string) => {
    try {
      await deleteMeetingById(id, apiKey)
      setMeetings((prev) => prev.filter((m) => m.meeting_id !== id))
      if (result?.meeting_id === id) setResult(null)
      setPendingDeleteId(null)
    } catch (err: unknown) {
      setHistoryError(err instanceof Error ? err.message : 'Delete failed.')
    }
  }

  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault()
      const next: ResultTab = activeTab === 'overview' ? 'transcript' : 'overview'
      setActiveTab(next)
      if (next === 'overview') {
        overviewTabRef.current?.focus()
      } else {
        transcriptTabRef.current?.focus()
      }
    }
  }

  const handleExportMarkdown = () => {
    if (!result) return
    triggerFileDownload(
      buildMarkdownExport(result),
      `${safeExportBasename(result.filename)}.md`,
      'text/markdown;charset=utf-8'
    )
  }

  const handleExportJson = () => {
    if (!result) return
    triggerFileDownload(
      buildJsonExport(result),
      `${safeExportBasename(result.filename)}.json`,
      'application/json;charset=utf-8'
    )
  }

  const handleCopySummary = async () => {
    if (!result) return
    try {
      await navigator.clipboard.writeText(buildMarkdownExport(result))
      setCopyFeedback('Copied Markdown summary.')
    } catch {
      setCopyFeedback('Clipboard unavailable — use Download Markdown instead.')
    }
  }

  const emailBadgeClass =
    result?.email.status === 'sent'
      ? 'badge badge-ok'
      : result?.email.status === 'failed'
        ? 'badge badge-err'
        : result?.email.status === 'skipped'
          ? 'badge badge-warn'
          : 'badge'

  return (
    <>
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              SM
            </span>
            <span className="brand-title">SmartMeet AI</span>
            {health && (
              <span className={health.demo_mode ? 'badge badge-warn' : 'badge badge-accent'}>
                {health.demo_mode ? 'Offline Demo' : health.provider_mode}
              </span>
            )}
          </div>
          <nav className="nav-group" aria-label="Primary navigation">
            <button
              type="button"
              className="nav-btn"
              aria-current={view === 'workspace' ? 'page' : undefined}
              onClick={() => setView('workspace')}
            >
              Workspace
            </button>
            <button
              type="button"
              className="nav-btn"
              aria-current={view === 'history' ? 'page' : undefined}
              onClick={() => setView('history')}
            >
              Recent Meetings
            </button>
          </nav>
        </div>
      </header>

      <main id="main-content" className="container">
        {healthError && (
          <div className="banner banner-error" role="alert">
            <span>{healthError}</span>
          </div>
        )}

        {health?.demo_mode && (
          <div className="banner banner-warn" role="note">
            <strong>Offline demonstration mode:</strong> No paid API keys are configured. The
            backend validates uploads and cleans up temporary files, but only returns a transcript
            when the uploaded audio SHA-256 matches the bundled synthetic sample meeting. Arbitrary
            recordings are rejected rather than fabricated.
          </div>
        )}

        {view === 'workspace' && (
          <>
            <div className="page-header">
              <h1>Meeting intelligence workspace</h1>
              <p className="page-subtitle">
                Upload a supported meeting recording or run the bundled synthetic sample to inspect
                the transcript, summary, decisions, open questions, and action items with explicit
                uncertainty when owners or due dates are not stated.
              </p>
            </div>

            <section className="card" aria-labelledby="upload-heading">
              <h2 id="upload-heading" className="card-title">
                1. Provide meeting audio
              </h2>
              <p className="card-desc">
                Supported formats: {allowedFormats.join(', ')} (max {formatBytes(maxUploadBytes)}).
                Audio is processed in temporary storage and deleted immediately after completion.
              </p>

              {health?.auth_required && (
                <div className="field" style={{ marginTop: 0, marginBottom: 16 }}>
                  <label htmlFor="api-key-input">Service API key</label>
                  <input
                    id="api-key-input"
                    className="input"
                    type="password"
                    autoComplete="off"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder="Enter server API_KEY to authenticate requests"
                  />
                </div>
              )}

              <div className="grid-two">
                <form onSubmit={handleSubmit} noValidate>
                  <div
                    className={`dropzone${dragOver ? ' is-dragover' : ''}`}
                    onDragOver={(e) => {
                      e.preventDefault()
                      setDragOver(true)
                    }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={(e) => {
                      e.preventDefault()
                      setDragOver(false)
                      const dropped = e.dataTransfer.files?.[0] ?? null
                      handleFileChange(dropped)
                    }}
                  >
                    <input
                      ref={fileInputRef}
                      id="audio-file-input"
                      type="file"
                      accept={allowedFormats.join(',')}
                      className="sr-only"
                      onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
                    />
                    <p style={{ margin: 0, fontWeight: 550 }}>
                      Drop an audio file here or browse from your device
                    </p>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => fileInputRef.current?.click()}
                    >
                      Choose audio file
                    </button>
                    <p className="dropzone-meta">
                      {allowedFormats.join(' · ')} — up to {formatBytes(maxUploadBytes)}
                    </p>
                    {selectedFile && (
                      <div className="selected-file" data-testid="selected-file">
                        <span>
                          <strong>{selectedFile.name}</strong> ({formatBytes(selectedFile.size)})
                        </span>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => {
                            setSelectedFile(null)
                            if (fileInputRef.current) fileInputRef.current.value = ''
                          }}
                          aria-label={`Remove ${selectedFile.name}`}
                        >
                          Clear
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="checkbox-row">
                    <input
                      id="send-email-checkbox"
                      type="checkbox"
                      checked={sendEmail}
                      onChange={(e) => setSendEmail(e.target.checked)}
                    />
                    <label htmlFor="send-email-checkbox">
                      Email summary after processing (optional explicit opt-in)
                      <br />
                      <span className="field-hint">
                        {health?.email_configured
                          ? 'SMTP is configured on the server.'
                          : 'SMTP is not configured on the server; delivery will be recorded as skipped.'}
                      </span>
                    </label>
                  </div>

                  {sendEmail && (
                    <div className="field">
                      <label htmlFor="attendee-emails-input">
                        Recipient email addresses (comma-separated)
                      </label>
                      <input
                        id="attendee-emails-input"
                        className="input"
                        type="text"
                        value={attendeeEmails}
                        onChange={(e) => setAttendeeEmails(e.target.value)}
                        placeholder="alice@example.com, bob@example.com"
                      />
                    </div>
                  )}

                  {validationError && (
                    <p className="banner banner-error" role="alert" style={{ marginTop: 14 }}>
                      {validationError}
                    </p>
                  )}

                  <div className="actions-row">
                    <button
                      type="submit"
                      className="btn btn-primary"
                      disabled={processing || !selectedFile}
                    >
                      {processing ? 'Processing…' : 'Process Meeting'}
                    </button>
                    {processing && (
                      <button type="button" className="btn" onClick={handleCancel}>
                        Cancel
                      </button>
                    )}
                  </div>
                </form>

                <div className="sample-box" aria-labelledby="sample-heading">
                  <div>
                    <h3 id="sample-heading" className="sample-title">
                      Bundled synthetic sample
                    </h3>
                    {samples.length > 0 ? (
                      samples.map((sample) => (
                        <div key={sample.id}>
                          <p className="sample-desc">{sample.description}</p>
                          <p className="sample-meta">
                            {sample.filename} · {formatBytes(sample.size_bytes)} · SHA-256{' '}
                            {sample.sha256.slice(0, 12)}…
                          </p>
                          <div style={{ marginTop: 14 }}>
                            <button
                              type="button"
                              className="btn btn-primary"
                              disabled={processing}
                              onClick={() => void handleRunSample(sample)}
                            >
                              Run sample meeting
                            </button>
                          </div>
                        </div>
                      ))
                    ) : (
                      <p className="sample-desc">
                        {health?.auth_required && !apiKey.trim()
                          ? 'Enter the service API key to load available sample fixtures.'
                          : 'No sample fixtures loaded.'}
                      </p>
                    )}
                  </div>
                </div>
              </div>
            </section>

            {processing && (
              <section className="card status-panel" aria-live="polite" role="status">
                <div className="status-text">
                  <span className="status-label">Processing meeting…</span>
                  <span className="status-sub">{statusMessage}</span>
                </div>
                <span className="badge badge-accent">In progress</span>
              </section>
            )}

            {processError && (
              <div className="banner banner-error" role="alert">
                <div>
                  <strong>Processing failed</strong>
                  {processError.code ? ` (${processError.code})` : ''}: {processError.message}
                </div>
                {lastAttempt && (
                  <button type="button" className="btn btn-sm" onClick={handleRetry}>
                    Retry
                  </button>
                )}
              </div>
            )}

            {result ? (
              <section className="card" aria-labelledby="result-heading">
                <div className="result-header">
                  <div>
                    <h2 id="result-heading" className="card-title">
                      {result.filename}
                    </h2>
                    <p className="card-desc" style={{ marginBottom: 0 }}>
                      ID <code style={{ fontFamily: 'var(--font-mono)' }}>{result.meeting_id}</code>{' '}
                      · Processed {formatDateTime(result.created_at)}
                    </p>
                    <div className="meta-strip">
                      {result.demo_mode && <span className="badge badge-warn">Demo fixture</span>}
                      <span className="badge">Transcript: {result.transcription_mode}</span>
                      <span className="badge">Extraction: {result.extraction_mode}</span>
                      <span className={emailBadgeClass}>Email: {result.email.status}</span>
                    </div>
                  </div>

                  <div className="export-bar" aria-label="Export meeting summary">
                    <button type="button" className="btn btn-sm" onClick={handleExportMarkdown}>
                      Download Markdown
                    </button>
                    <button type="button" className="btn btn-sm" onClick={handleExportJson}>
                      Download JSON
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => void handleCopySummary()}>
                      Copy Summary
                    </button>
                  </div>
                </div>

                {copyFeedback && (
                  <p className="field-hint" role="status" style={{ marginTop: 8 }}>
                    {copyFeedback}
                  </p>
                )}

                {result.transcript_coverage.truncated && result.transcript_coverage.notice && (
                  <div className="banner banner-warn" role="note" style={{ marginTop: 14 }}>
                    <strong>Incomplete transcript coverage:</strong>{' '}
                    {result.transcript_coverage.notice}
                  </div>
                )}

                {result.email.error && (
                  <div className="banner banner-info" role="note" style={{ marginTop: 12 }}>
                    Email delivery ({result.email.status}): {result.email.error}
                  </div>
                )}

                <div
                  className="tablist"
                  role="tablist"
                  aria-label="Meeting details"
                  onKeyDown={handleTabKeyDown}
                >
                  <button
                    ref={overviewTabRef}
                    type="button"
                    role="tab"
                    id="tab-overview"
                    className="tab"
                    aria-selected={activeTab === 'overview'}
                    aria-controls="panel-overview"
                    tabIndex={activeTab === 'overview' ? 0 : -1}
                    onClick={() => setActiveTab('overview')}
                  >
                    Overview
                  </button>
                  <button
                    ref={transcriptTabRef}
                    type="button"
                    role="tab"
                    id="tab-transcript"
                    className="tab"
                    aria-selected={activeTab === 'transcript'}
                    aria-controls="panel-transcript"
                    tabIndex={activeTab === 'transcript' ? 0 : -1}
                    onClick={() => setActiveTab('transcript')}
                  >
                    Transcript
                  </button>
                </div>

                {activeTab === 'overview' && (
                  <div role="tabpanel" id="panel-overview" aria-labelledby="tab-overview">
                    <h3 className="section-heading" style={{ marginTop: 0 }}>
                      Summary
                    </h3>
                    <p style={{ marginTop: 0 }}>{result.summary}</p>

                    <h3 className="section-heading">
                      Action items ({result.action_items.length})
                    </h3>
                    {result.action_items.length > 0 ? (
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th scope="col">Task</th>
                              <th scope="col">Owner</th>
                              <th scope="col">Due date</th>
                              <th scope="col">Priority</th>
                            </tr>
                          </thead>
                          <tbody>
                            {result.action_items.map((item, idx) => (
                              <tr key={`${item.task}-${idx}`}>
                                <td>{item.task}</td>
                                <td>
                                  {item.owner ?? (
                                    <span className="muted-italic">Not stated</span>
                                  )}
                                </td>
                                <td>
                                  {item.due ?? (
                                    <span className="muted-italic">Not stated</span>
                                  )}
                                </td>
                                <td>
                                  <span className="badge">{item.priority}</span>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p className="muted-italic">No action items were stated.</p>
                    )}

                    <h3 className="section-heading">Decisions ({result.decisions.length})</h3>
                    {result.decisions.length > 0 ? (
                      <ul className="clean-list">
                        {result.decisions.map((decision, idx) => (
                          <li key={idx}>{decision}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted-italic">No explicit decisions were extracted.</p>
                    )}

                    <h3 className="section-heading">
                      Open questions ({result.open_questions.length})
                    </h3>
                    {result.open_questions.length > 0 ? (
                      <ul className="clean-list">
                        {result.open_questions.map((question, idx) => (
                          <li key={idx}>{question}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted-italic">No unresolved questions were recorded.</p>
                    )}
                  </div>
                )}

                {activeTab === 'transcript' && (
                  <div role="tabpanel" id="panel-transcript" aria-labelledby="tab-transcript">
                    <p className="field-hint" style={{ marginBottom: 10 }}>
                      Coverage: {result.transcript_coverage.analyzed_chars} /{' '}
                      {result.transcript_coverage.total_chars} characters analyzed (
                      {Math.round(result.transcript_coverage.coverage_ratio * 100)}%).
                    </p>
                    {result.transcript ? (
                      <pre className="transcript-box">{result.transcript}</pre>
                    ) : (
                      <p className="muted-italic">
                        Transcript storage is disabled on this server (metadata and extracted notes
                        only).
                      </p>
                    )}
                  </div>
                )}
              </section>
            ) : (
              !processing && (
                <section className="card empty-state" aria-label="Results empty state">
                  No meeting processed yet. Run the bundled sample meeting or upload a supported
                  audio file to see structured results here.
                </section>
              )
            )}
          </>
        )}

        {view === 'history' && (
          <section className="card" aria-labelledby="history-heading">
            <div className="result-header" style={{ marginBottom: 12 }}>
              <div>
                <h1 id="history-heading" className="card-title" style={{ fontSize: 22 }}>
                  Recent meetings
                </h1>
                <p className="card-desc" style={{ marginBottom: 0 }}>
                  Persisted summaries stored in SQLite. Audio files are never retained.
                </p>
              </div>
              <button type="button" className="btn btn-sm" onClick={() => void loadHistory()}>
                Refresh
              </button>
            </div>

            {historyError && (
              <div className="banner banner-error" role="alert" style={{ marginBottom: 14 }}>
                {historyError}
              </div>
            )}

            {historyLoading ? (
              <p className="empty-state">Loading persisted meetings…</p>
            ) : meetings.length === 0 ? (
              <p className="empty-state">No processed meetings saved yet.</p>
            ) : (
              <div>
                {meetings.map((m) => (
                  <article key={m.meeting_id} className="meeting-row">
                    <div className="meeting-row-main">
                      <h2 className="meeting-row-title">{m.filename}</h2>
                      <p className="meeting-row-summary">{m.summary}</p>
                      <div className="meta-strip">
                        <span className="badge">{formatDateTime(m.created_at)}</span>
                        {m.demo_mode && <span className="badge badge-warn">Demo fixture</span>}
                        <span className="badge">Email: {m.email.status}</span>
                      </div>
                    </div>
                    <div className="export-bar">
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void handleOpenSavedMeeting(m.meeting_id)}
                      >
                        Open
                      </button>
                      {pendingDeleteId === m.meeting_id ? (
                        <>
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            onClick={() => void handleDeleteMeeting(m.meeting_id)}
                          >
                            Confirm delete
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setPendingDeleteId(null)}
                          >
                            Cancel
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => setPendingDeleteId(m.meeting_id)}
                        >
                          Delete
                        </button>
                      )}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>
        )}
      </main>

      <footer className="footer">
        SmartMeet AI — SQLite-backed meeting intelligence baseline. Unknown owners and due dates
        remain explicitly marked as &ldquo;Not stated&rdquo;.
      </footer>
    </>
  )
}
