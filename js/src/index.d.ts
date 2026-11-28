export declare class FlagCovHook {
  finally(hookContext: unknown, details?: unknown): void;
}
export interface EvaluationRecord {
  flag: string; value: unknown; value_type: string; variant: string | null; reason: string | null;
  default_value: unknown; targeting_key: string | null; traits: Record<string, string | number | boolean>;
  source: 'openfeature-js'; test: string | null;
}
export declare function getRecords(): EvaluationRecord[];
export declare function clearRecords(): void;
export declare function setCurrentTest(name: string | null | undefined): void;
export declare function writeEvaluations(dir?: string): string | null;
export declare function installFlagCov<T extends { addHooks(...hooks: unknown[]): unknown }>(OpenFeature: T, options?: { writeOnExit?: boolean; dir?: string }): T;
export declare const OFF: unique symbol;
export declare function flagOverride(OpenFeature: unknown, overrides: Record<string, unknown>, domain?: string): () => void;
