import assert from 'node:assert/strict'
import test from 'node:test'

import type { LLMProviderSpec } from '@ihub/utils/types/chat'

import { resolveFieldValue } from './connection-form/form-values.ts'
import { buildLLMFields } from './llm-provider-fields.ts'

const providers: LLMProviderSpec[] = [
  {
    id: 'ollama',
    label: 'Ollama',
    fields: [
      {
        name: 'url',
        label: 'URL',
        input_type: 'text',
        required: true,
        hint: 'e.g. http://localhost:11434',
      },
      {
        name: 'model',
        label: 'Model',
        input_type: 'text',
        required: true,
        hint: null,
      },
    ],
  },
  {
    id: 'openai_compatible',
    label: 'OpenAI Compatible API',
    fields: [
      {
        name: 'url',
        label: 'Base URL',
        input_type: 'text',
        required: true,
        hint: 'Include /v1',
      },
      {
        name: 'model',
        label: 'Model',
        input_type: 'text',
        required: true,
        hint: null,
      },
      {
        name: 'api_key',
        label: 'API Key',
        input_type: 'password',
        required: false,
        hint: null,
      },
    ],
  },
]

const fields = buildLLMFields(providers)
const field = (name: string) => {
  const found = fields.find((candidate) => candidate.name === name)
  assert.ok(found, `missing field ${name}`)
  return found
}
const isHidden = (name: string, values: Record<string, unknown>) => {
  const { hidden } = field(name)
  return typeof hidden === 'function' ? hidden(values) : Boolean(hidden)
}

test('provider select offers the backend providers except retired ones', () => {
  assert.deepEqual(field('provider').options, [
    { label: 'OpenAI Compatible API', value: 'openai_compatible' },
  ])
})

test('a server already using a retired provider keeps it in its edit form', () => {
  const editFields = buildLLMFields(providers, 'edit', 'ollama')
  const select = editFields.find((candidate) => candidate.name === 'provider')

  assert.deepEqual(select?.options, [
    { label: 'Ollama', value: 'ollama' },
    { label: 'OpenAI Compatible API', value: 'openai_compatible' },
  ])
})

test('each connection field appears once', () => {
  const names = fields.map((candidate) => candidate.name)

  assert.deepEqual(names, ['label', 'provider', 'url', 'model', 'api_key'])
})

test('fields follow the selected provider', () => {
  const ollama = { provider: 'ollama' }
  const compatible = { provider: 'openai_compatible' }

  assert.equal(resolveFieldValue(field('url').label, ollama), 'URL')
  assert.equal(resolveFieldValue(field('url').label, compatible), 'Base URL')
  assert.equal(
    resolveFieldValue(field('url').placeholder, compatible),
    'Include /v1',
  )
  assert.equal(isHidden('api_key', ollama), true)
  assert.equal(isHidden('api_key', compatible), false)
})

test('optional fields are labelled and not required', () => {
  const compatible = { provider: 'openai_compatible' }

  assert.equal(
    resolveFieldValue(field('api_key').label, compatible),
    'API Key (optional)',
  )
  assert.equal(resolveFieldValue(field('api_key').required, compatible), false)
  assert.equal(resolveFieldValue(field('url').required, compatible), true)
})

test('only fields shared by every provider show before a provider is chosen', () => {
  assert.equal(isHidden('url', {}), false)
  assert.equal(isHidden('model', {}), false)
  assert.equal(isHidden('api_key', {}), true)
})

test('builds only the base fields when no providers are loaded', () => {
  assert.deepEqual(
    buildLLMFields([]).map((candidate) => candidate.name),
    ['label', 'provider'],
  )
})

test('secret fields are not required when editing', () => {
  const editFields = buildLLMFields(
    [
      {
        id: 'azure',
        label: 'Azure OpenAI',
        fields: [
          {
            name: 'api_key',
            label: 'API Key',
            input_type: 'password',
            required: true,
            hint: null,
          },
        ],
      },
    ],
    'edit',
  )
  const apiKey = editFields.find((candidate) => candidate.name === 'api_key')
  const azure = { provider: 'azure' }

  assert.equal(resolveFieldValue(apiKey?.required, azure), false)
  assert.equal(resolveFieldValue(apiKey?.label, azure), 'API Key')
})
