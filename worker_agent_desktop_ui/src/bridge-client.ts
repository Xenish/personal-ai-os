import { invoke } from "@tauri-apps/api/core";

import {
	type DesktopAggregateStatus,
	type DesktopLifecycleResult,
	type SchemaCompatibilityError,
	type UiCommandError,
	isSchemaCompatibilityError,
	isUiCommandError,
	parseLifecyclePayload,
	parseStatusPayload,
} from "./bridge-types";

export interface DesktopUiClient {
	getStatus(): Promise<DesktopAggregateStatus | SchemaCompatibilityError>;
	startWorker(): Promise<DesktopLifecycleResult>;
	stopWorker(): Promise<DesktopLifecycleResult>;
	restartWorker(): Promise<DesktopLifecycleResult>;
	runDiagnostics(): Promise<DesktopLifecycleResult>;
}

function normalizeInvokeError(error: unknown): UiCommandError {
	if (isUiCommandError(error)) {
		return error;
	}
	if (typeof error === "string") {
		return {
			code: "TAURI_INVOKE_ERROR",
			message: error,
		};
	}
	if (error && typeof error === "object" && "message" in error) {
		return {
			code: "TAURI_INVOKE_ERROR",
			message: String((error as { message: unknown }).message),
		};
	}
	return {
		code: "TAURI_INVOKE_ERROR",
		message: "The desktop bridge command failed.",
	};
}

async function invokeStatus(
	command: string,
): Promise<DesktopAggregateStatus | SchemaCompatibilityError> {
	try {
		return parseStatusPayload(await invoke(command));
	} catch (error) {
		throw normalizeInvokeError(error);
	}
}

async function invokeLifecycle(
	command: string,
): Promise<DesktopLifecycleResult> {
	try {
		const parsed = parseLifecyclePayload(await invoke(command));
		if (parsed.status !== null) {
			const status = parseStatusPayload(parsed.status);
			if (isSchemaCompatibilityError(status)) {
				return {
					...parsed,
					status: null,
					status_schema_error: status,
				};
			}
			return {
				...parsed,
				status,
			};
		}
		return parsed;
	} catch (error) {
		throw normalizeInvokeError(error);
	}
}

export class TauriDesktopUiClient implements DesktopUiClient {
	async getStatus(): Promise<
		DesktopAggregateStatus | SchemaCompatibilityError
	> {
		return invokeStatus("get_status");
	}

	async startWorker(): Promise<DesktopLifecycleResult> {
		return invokeLifecycle("start_worker");
	}

	async stopWorker(): Promise<DesktopLifecycleResult> {
		return invokeLifecycle("stop_worker");
	}

	async restartWorker(): Promise<DesktopLifecycleResult> {
		return invokeLifecycle("restart_worker");
	}

	async runDiagnostics(): Promise<DesktopLifecycleResult> {
		return invokeLifecycle("run_diagnostics");
	}
}

export function createDefaultClient(): DesktopUiClient {
	return new TauriDesktopUiClient();
}
