import { expect, test } from '@playwright/test'

test('end-to-end sample meeting, export, keyboard tabs, and mobile layout', async ({ page }) => {
  await page.goto('/')

  // Initial state discloses offline demo mode truthfully.
  await expect(page.getByText(/Offline demonstration mode:/i)).toBeVisible()
  await page.screenshot({ path: 'e2e-artifacts/01-desktop-workspace.png', fullPage: true })

  // Run bundled synthetic sample through the real multipart upload + backend pipeline.
  await page.getByRole('button', { name: /Run sample meeting/i }).click()
  const panel = page.getByRole('tabpanel')
  await expect(
    panel.getByRole('listitem').filter({ hasText: /twenty pilot teams first/i })
  ).toBeVisible({ timeout: 10000 })
  await expect(panel.getByRole('cell', { name: 'Arjun', exact: true })).toBeVisible()
  await expect(panel.getByRole('cell', { name: '2026-07-03', exact: true })).toBeVisible()
  await expect(panel.getByRole('cell', { name: 'Not stated', exact: true }).first()).toBeVisible()

  await page.screenshot({ path: 'e2e-artifacts/02-desktop-results.png', fullPage: true })

  // Verify Markdown export triggers real download.
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: 'Download Markdown' }).click(),
  ])
  expect(download.suggestedFilename()).toBe('sample_q3_planning.md')

  // Keyboard arrow navigation between Overview and Transcript tabs.
  const overviewTab = page.getByRole('tab', { name: 'Overview' })
  await overviewTab.focus()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByRole('tab', { name: 'Transcript' })).toHaveAttribute(
    'aria-selected',
    'true'
  )
  await expect(page.getByText(/Priya: Thanks for joining/i)).toBeVisible()

  // Recent Meetings shows the persisted record.
  await page.getByRole('button', { name: 'Recent Meetings' }).click()
  await expect(page.getByText('sample_q3_planning.wav').first()).toBeVisible()

  // Reject unsupported file extension client-side cleanly.
  await page.getByRole('button', { name: 'Workspace' }).click()
  const fileInput = page.locator('#audio-file-input')
  await fileInput.setInputFiles({
    name: 'bad.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('not audio'),
  })
  await expect(page.getByRole('alert')).toContainText(/Unsupported file type/i)

  // Verify mobile viewport has no horizontal overflow.
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: 'e2e-artifacts/03-mobile-view.png', fullPage: true })
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth
  )
  expect(overflow).toBeLessThanOrEqual(2)
})
