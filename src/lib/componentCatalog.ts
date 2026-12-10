import componentCatalogJSON from '@/lib/catalog.json'

export interface FederateDefinition {
  directory: string
  execute_function: string
  static_inputs: Array<Record<string, unknown>>
  dynamic_inputs: Array<Record<string, unknown>>
  dynamic_outputs: Array<Record<string, unknown>>
}

export interface ComponentDefinition {
  id: string
  name: string
  description: string
  definitionFile: string
  definition: FederateDefinition
  inputSchema?: Record<string, unknown>
}

export const COMPONENT_CATALOG: ComponentDefinition[] = componentCatalogJSON

export function makeDefaults(inputSchema: Record<string, unknown>) {
  const props = inputSchema.properties
  if (typeof props === 'object' && props !== null) {
    return Object.fromEntries(
      Object.entries(props)
        .filter(([, value]) => value.default !== undefined)
        .map(([key, value]) => [key, structuredClone(value.default)])
    )
  } else {
    return {}
  }
}

export const ROLES = [
  'source',
  'preprocessing',
  'algorithm',
  'output',
  'other',
] as const
export type Role = (typeof ROLES)[number]

export const SECTIONS = [
  'common',
  'distribution-state-estimation',
  'optimal-power-flow',
  'ev-scheduling',
  'emt-simulation',
  'other',
] as const
export type Section = (typeof SECTIONS)[number]

export const SECTION_LABELS: Record<Section, string> = {
  common: 'Common',
  'distribution-state-estimation': 'Distribution State Estimation',
  'optimal-power-flow': 'Optimal Power Flow',
  'ev-scheduling': 'EV Scheduling',
  'emt-simulation': 'EMT Simulation',
  other: 'Other',
}

export interface ComponentCategory {
  section: Section
  role: Role
}

export const SECTION_MAP: Record<string, ComponentCategory> = {
  Feeder: { section: 'common', role: 'source' },
  LinDistFlowComponent: {
    section: 'distribution-state-estimation',
    role: 'algorithm',
  },
  MeasurementComponent: { section: 'common', role: 'preprocessing' },
  NlpDopfComponent: { section: 'optimal-power-flow', role: 'algorithm' },
  NlpDsseComponent: {
    section: 'distribution-state-estimation',
    role: 'algorithm',
  },
  OMOOComponent: {
    section: 'optimal-power-flow',
    role: 'algorithm',
  },
  DOPFPSOComponent: { section: 'optimal-power-flow', role: 'algorithm' },
  DSSEGNWLSComponent: {
    section: 'distribution-state-estimation',
    role: 'algorithm',
  },
  EVCSComponent: {
    section: 'ev-scheduling',
    role: 'algorithm',
  },
  PnnlDopfAdmmComponent: {
    section: 'optimal-power-flow',
    role: 'algorithm',
  },
  PnnlDsseEkfComponent: {
    section: 'distribution-state-estimation',
    role: 'algorithm',
  },
  PnnlHubControlComponent: {
    section: 'optimal-power-flow',
    role: 'algorithm',
  },
  PnnlHubPowerComponent: {
    section: 'optimal-power-flow',
    role: 'algorithm',
  },
  PnnlHubVoltageComponent: {
    section: 'optimal-power-flow',
    role: 'algorithm',
  },
  Recorder: {
    section: 'common',
    role: 'output',
  },
  StateEstimatorComponent: {
    section: 'distribution-state-estimation',
    role: 'algorithm',
  },
  PlayerComponent: {
    section: 'common',
    role: 'source',
  },
  PnnlEmtSwodComponent: {
    section: 'emt-simulation',
    role: 'algorithm',
  },
}

export function getCategory(id: string): ComponentCategory {
  if (id in SECTION_MAP) {
    return SECTION_MAP[id]
  } else {
    return { section: 'other', role: 'other' }
  }
}
