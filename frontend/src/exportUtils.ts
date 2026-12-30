import type { MeetingRecord } from './types'

export function buildMarkdownExport(meeting: MeetingRecord): string {
  const lines: string[] = [
    `# Meeting Summary — ${meeting.filename}`,
    '',
    `- **Meeting ID:** \`${meeting.meeting_id}\``,
    `- **Processed At:** ${meeting.created_at}`,
    `- **Transcription Mode:** \`${meeting.transcription_mode}\``,
    `- **Extraction Mode:** \`${meeting.extraction_mode}\``,
    `- **Demo Mode:** ${meeting.demo_mode ? 'Yes (offline synthetic fixture)' : 'No'}`,
    `- **Email Delivery:** ${meeting.email.status}`,
  ]

  if (meeting.transcript_coverage.truncated && meeting.transcript_coverage.notice) {
    lines.push(`- **Transcript Coverage Warning:** ${meeting.transcript_coverage.notice}`)
  }

  lines.push('', '## Summary', '', meeting.summary, '', '## Action Items', '')
  if (meeting.action_items.length > 0) {
    lines.push('| Task | Owner | Due Date | Priority |')
    lines.push('| --- | --- | --- | --- |')
    for (const item of meeting.action_items) {
      const task = item.task.replace(/\|/g, '\\|')
      const owner = item.owner ? item.owner.replace(/\|/g, '\\|') : 'Not stated'
      const due = item.due ?? 'Not stated'
      lines.push(`| ${task} | ${owner} | ${due} | ${item.priority} |`)
    }
  } else {
    lines.push('_No action items extracted._')
  }

  lines.push('', '## Decisions', '')
  if (meeting.decisions.length > 0) {
    for (const decision of meeting.decisions) {
      lines.push(`- ${decision}`)
    }
  } else {
    lines.push('_No explicit decisions extracted._')
  }

  lines.push('', '## Open Questions', '')
  if (meeting.open_questions.length > 0) {
    for (const question of meeting.open_questions) {
      lines.push(`- ${question}`)
    }
  } else {
    lines.push('_No open questions recorded._')
  }

  if (meeting.transcript) {
    lines.push('', '## Transcript', '', meeting.transcript)
  }

  return `${lines.join('\n')}\n`
}

export function buildJsonExport(meeting: MeetingRecord): string {
  return `${JSON.stringify(meeting, null, 2)}\n`
}

export function triggerFileDownload(
  content: string,
  filename: string,
  mimeType: string
): void {
  const blob = new Blob([content], { type: mimeType })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function safeExportBasename(rawFilename: string): string {
  const base = rawFilename.replace(/\.[^.]+$/, '').replace(/[^A-Za-z0-9_-]+/g, '-')
  return (base.replace(/^-+|-+$/g, '') || 'meeting-summary').slice(0, 64)
}
