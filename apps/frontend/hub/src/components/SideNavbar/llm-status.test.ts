import assert from 'node:assert/strict'
import test from 'node:test'

import { deriveLLMStatus } from './llm-status.ts'

test('shows the probe result and its detail', () => {
  assert.deepEqual(
    deriveLLMStatus(
      { status: 'warning', detail: "Model 'm' is not installed." },
      undefined,
    ),
    { status: 'warning', tooltip: "Model 'm' is not installed." },
  )
})

test('keeps showing the last result while a refresh fails', () => {
  assert.equal(
    deriveLLMStatus({ status: 'connected', detail: 'ok' }, new Error('x'))
      .status,
    'connected',
  )
})

test('is neutral, not red, when iHub could not run the check', () => {
  assert.equal(deriveLLMStatus(undefined, new Error('x')).status, 'unavailable')
})

test('shows connecting before the first result', () => {
  assert.equal(deriveLLMStatus(undefined, undefined).status, 'connecting')
})
