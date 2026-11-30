import assert from 'node:assert/strict'
import test from 'node:test'

import { GET } from './route.ts'

test('health returns ok without a session', async () => {
  const response = GET()

  assert.equal(response.status, 200)
  assert.deepEqual(await response.json(), { status: 'ok' })
})
