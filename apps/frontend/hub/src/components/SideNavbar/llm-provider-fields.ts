import type { LLMProviderField, LLMProviderSpec } from '@ihub/utils/types/chat'
import type { FieldDef } from '@ihub/utils/types/types'

/** Order in which provider-specific fields appear in the form. */
const PROVIDER_FIELD_ORDER: LLMProviderField['name'][] = [
  'url',
  'model',
  'api_key',
  'api_version',
  'deployment_name',
]

/**
 * Providers no longer offered when adding or switching to a server. The backend
 * still supports them, so servers already using one keep working and keep it
 * in their own edit form.
 */
const RETIRED_PROVIDER_IDS = ['ollama']

/**
 * Builds the LLM server form from the providers the backend supports.
 *
 * Each connection field appears once. Its label, hint, requiredness and
 * visibility follow the selected provider, so adding a provider on the backend
 * needs no change here. When editing, secret fields are never required because
 * a blank one keeps the stored value. With no provider selected, only the fields every
 * provider uses are shown. Retired providers are left out of the provider
 * select unless `currentProvider` names one, so an existing server keeps its own.
 */
export function buildLLMFields(
  providers: LLMProviderSpec[],
  mode: 'create' | 'edit' = 'create',
  currentProvider?: string,
): FieldDef[] {
  const providerField = (
    providerId: unknown,
    name: LLMProviderField['name'],
  ): LLMProviderField | undefined =>
    providers
      .find((provider) => provider.id === providerId)
      ?.fields.find((field) => field.name === name)

  const connectionFields = PROVIDER_FIELD_ORDER.flatMap((name): FieldDef[] => {
    const definitions = providers.flatMap((provider) =>
      provider.fields.filter((field) => field.name === name),
    )
    if (definitions.length === 0) {
      return []
    }
    const usedByEveryProvider = definitions.length === providers.length

    return [
      {
        name,
        type: definitions[0].input_type,
        label: (formValues) => {
          const field = providerField(formValues.provider, name)
          if (!field) {
            return definitions[0].label
          }
          return field.required ? field.label : `${field.label} (optional)`
        },
        placeholder: (formValues) =>
          providerField(formValues.provider, name)?.hint ?? '',
        required: (formValues) => {
          const field = providerField(formValues.provider, name)
          if (mode === 'edit' && field?.input_type === 'password') {
            return false
          }
          return field?.required ?? false
        },
        hidden: (formValues) =>
          formValues.provider
            ? providerField(formValues.provider, name) === undefined
            : !usedByEveryProvider,
      },
    ]
  })

  return [
    {
      name: 'label',
      label: 'Name',
      type: 'text',
      placeholder: 'Enter a label for the LLM server',
      required: true,
    },
    {
      name: 'provider',
      label: 'LLM Provider',
      type: 'select',
      options: providers
        .filter(
          (provider) =>
            !RETIRED_PROVIDER_IDS.includes(provider.id) ||
            provider.id === currentProvider,
        )
        .map((provider) => ({
          label: provider.label,
          value: provider.id,
        })),
      placeholder: 'Select provider from list',
      required: true,
    },
    ...connectionFields,
  ]
}
