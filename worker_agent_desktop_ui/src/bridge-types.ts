export type DesktopOverallState =
	| "healthy"
	| "busy"
	| "degraded"
	| "stopped"
	| "maintenance"
	| "pairing_required"
	| "profile_selection_required"
	| "unreachable";

export type DesktopMaintenanceReason =
	| "draining"
	| "updating"
	| "migration"
	| "repair"
	| "unknown";

export type DesktopComponentState =
	| "connected"
	| "degraded"
	| "running"
	| "stopped"
	| "unavailable"
	| "pairing_required"
	| "profile_selection_required"
	| "online"
	| "offline"
	| "busy"
	| "draining";

export type HeartbeatFreshness = "fresh" | "stale" | "unknown";

export type BridgeIssueSeverity = "info" | "warning" | "error";

export interface BridgeIssue {
	component: string;
	code: string;
	message: string;
	severity: BridgeIssueSeverity;
}

export interface DesktopProfileSummary {
	profile_id: string;
	display_name: string | null;
	core_url: string;
	worker_id: string;
	credential_store_backend: string;
	agent_version: string | null;
	saved_at: string;
	runtime_configuration: Record<string, unknown>;
}

export interface DesktopLaunchAgentStatus {
	state: DesktopComponentState;
	loaded: boolean;
	selected_profile_id: string | null;
	supervisor_pid: number | null;
	config_version: number | null;
	validation_errors: string[];
	error_code: string | null;
	error_message: string | null;
}

export interface DesktopSupervisorProcessInfo {
	pid: number | null;
	started_at: string | null;
	last_exit_at: string | null;
	last_exit_code: number | null;
	agent_version: string | null;
	restart_count: number;
	next_restart_at: string | null;
}

export interface DesktopSupervisorStatus {
	state: DesktopComponentState;
	selected_profile_id: string | null;
	worker_id: string | null;
	process: DesktopSupervisorProcessInfo;
	last_error_code: string | null;
	recent_events: string[];
	recent_logs: string[];
	error_code: string | null;
	error_message: string | null;
}

export interface DesktopCoreStatus {
	state: DesktopComponentState;
	checked_at: string;
	checked_url: string;
	error_code: string | null;
	error_message: string | null;
}

export interface DesktopHeartbeatStatus {
	last_successful_heartbeat_at: string | null;
	age_seconds: number | null;
	freshness: HeartbeatFreshness;
}

export interface DesktopWorkerStatus {
	state: DesktopComponentState;
	worker_id: string | null;
	display_name: string | null;
	approved_capabilities: string[];
	effective_capabilities: string[];
	allowed_job_types: string[];
	max_concurrent_jobs: number | null;
	last_heartbeat_at: string | null;
	heartbeat: DesktopHeartbeatStatus;
	error_code: string | null;
	error_message: string | null;
}

export type DiagnosticStatus =
	| "installed"
	| "missing"
	| "incompatible"
	| "unavailable"
	| "optional"
	| "approval_required"
	| "unknown"
	| "error";

export type DiagnosticSeverity = "info" | "warning" | "error" | "blocking";

export interface DiagnosticCheckResult {
	check_id: string;
	category: string;
	display_name: string;
	status: DiagnosticStatus;
	severity: DiagnosticSeverity;
	required: boolean;
	user_facing_status: string;
	short_summary: string;
	observed_value: unknown | null;
	expected_value: unknown | null;
	version: string | null;
	detector_version: string;
	checked_at: string;
	remediation_code: string | null;
	remediation_hint: string | null;
	capability_ids: string[];
	metadata: Record<string, unknown>;
}

export interface DesktopAggregateStatus {
	schema_version: 1;
	bridge_version: string;
	overall_state: DesktopOverallState;
	maintenance_reason: DesktopMaintenanceReason | null;
	profile: DesktopProfileSummary | null;
	launch_agent: DesktopLaunchAgentStatus;
	supervisor: DesktopSupervisorStatus;
	worker: DesktopWorkerStatus;
	core: DesktopCoreStatus;
	diagnostics: DiagnosticCheckResult[];
	errors: BridgeIssue[];
	warnings: BridgeIssue[];
	generated_at: string;
}

export type DesktopLifecycleOperation =
	| "start"
	| "stop"
	| "restart"
	| "refresh"
	| "run_diagnostics";

export interface DesktopLifecycleResult {
	operation: DesktopLifecycleOperation;
	ok: boolean;
	detail: string;
	status: DesktopAggregateStatus | null;
	status_schema_error?: SchemaCompatibilityError | null;
	errors: BridgeIssue[];
}

export interface UiCommandError {
	code: string;
	message: string;
	technical_detail?: string | null;
}

export interface SchemaCompatibilityError {
	kind: "unsupported_schema";
	schemaVersion: number;
	supportedVersions: number[];
	bridgeVersion?: string | null;
}

export function isSchemaCompatibilityError(
	value: DesktopAggregateStatus | SchemaCompatibilityError,
): value is SchemaCompatibilityError {
	return "kind" in value && value.kind === "unsupported_schema";
}

export function isUiCommandError(value: unknown): value is UiCommandError {
	if (!value || typeof value !== "object") {
		return false;
	}
	const candidate = value as Record<string, unknown>;
	return (
		typeof candidate.code === "string" && typeof candidate.message === "string"
	);
}

export function parseStatusPayload(
	payload: unknown,
): DesktopAggregateStatus | SchemaCompatibilityError {
	if (!payload || typeof payload !== "object") {
		throw new Error("Status payload is not an object.");
	}
	const candidate = payload as Record<string, unknown>;
	const schemaVersion = candidate.schema_version;
	if (typeof schemaVersion !== "number") {
		throw new Error("Status payload is missing schema_version.");
	}
	if (schemaVersion !== 1) {
		return {
			kind: "unsupported_schema",
			schemaVersion,
			supportedVersions: [1],
			bridgeVersion:
				typeof candidate.bridge_version === "string"
					? candidate.bridge_version
					: null,
		};
	}
	return candidate as unknown as DesktopAggregateStatus;
}

export function parseLifecyclePayload(
	payload: unknown,
): DesktopLifecycleResult {
	if (!payload || typeof payload !== "object") {
		throw new Error("Lifecycle payload is not an object.");
	}
	return payload as DesktopLifecycleResult;
}
