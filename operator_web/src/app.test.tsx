import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OperatorWebApp } from "./app";

function renderApp(initialPath = "/dashboard") {
	return render(
		<MemoryRouter initialEntries={[initialPath]}>
			<OperatorWebApp />
		</MemoryRouter>,
	);
}

const toolListPageOne = {
	items: [
		{
			tool_id: "tool.echo",
			name: "Echo Tool",
			description: "Echoes a message safely.",
			active_version: "1.0.0",
			enabled: true,
			risk_level: "low",
			execution_location: "worker_job_system",
			required_worker_capabilities: [],
			required_trust_level: "standard",
			binding: {
				binding_type: "job_type",
				job_type: "echo",
				execution_profile: null,
			},
			created_at: "2026-07-16T12:00:00Z",
		},
	],
	next_cursor: "cursor-2",
};

const toolListPageTwo = {
	items: [
		{
			tool_id: "tool.python_script",
			name: "Python Script Tool",
			description: "Runs a curated python_script job.",
			active_version: "1.1.0",
			enabled: false,
			risk_level: "high",
			execution_location: "worker_job_system",
			required_worker_capabilities: ["docker", "python_script_v1"],
			required_trust_level: "high",
			binding: {
				binding_type: "job_type",
				job_type: "python_script",
				execution_profile: "python-safe-offline-v1",
			},
			created_at: "2026-07-16T13:00:00Z",
		},
	],
	next_cursor: null,
};

const toolDetailResponse = {
	tool_id: "tool.python_script",
	name: "Python <strong>Script</strong> Tool",
	description: "<img src=x onerror=alert(1)> sandboxed python execution",
	active_version: "1.1.0",
	enabled: false,
	risk_level: "critical",
	execution_location: "worker_job_system",
	required_worker_capabilities: ["docker", "python_script_v1"],
	required_trust_level: "high" as const,
	binding: {
		binding_type: "job_type",
		job_type: "python_script",
		execution_profile: "python-safe-offline-v1",
	},
	created_at: "2026-07-16T13:00:00Z",
	input_schema: {
		type: "object",
		properties: { script_artifact_id: { type: "string" } },
	},
	output_schema: {
		type: "object",
		properties: { exit_code: { type: "integer" } },
	},
	permission_scopes: ["jobs:create", "artifacts:read"],
	approval_policy: "operator_approval_required",
	timeout_seconds: 300,
	resource_limits: { cpu: "1", memory_mb: 512 },
	implementation_version: "worker-python-script-2026-07-16",
	provenance: { source: "seed", module: "tool_registry_v1a" },
	deprecation_state: "deprecated",
	immutable_manifest_hash: "sha256:tool-python-script-v1",
};

const toolVersionsResponse = {
	items: [
		{
			tool_id: "tool.python_script",
			version: "1.1.0",
			name: "Python Script Tool",
			description: "Runs a curated python_script job.",
			is_active: true,
			enabled: false,
			input_schema: { type: "object" },
			output_schema: { type: "object" },
			execution_location: "worker_job_system",
			required_worker_capabilities: ["docker", "python_script_v1"],
			required_trust_level: "high",
			permission_scopes: ["jobs:create"],
			risk_level: "high",
			approval_policy: "operator_approval_required",
			timeout_seconds: 300,
			resource_limits: { cpu: "1" },
			implementation_version: "worker-python-script-2026-07-16",
			provenance: { source: "seed" },
			deprecation_state: "active",
			immutable_manifest_hash: "sha256:tool-python-script-v1-1-0",
			binding: {
				binding_type: "job_type",
				job_type: "python_script",
				execution_profile: "python-safe-offline-v1",
			},
			created_at: "2026-07-16T13:00:00Z",
		},
		{
			tool_id: "tool.python_script",
			version: "1.0.0",
			name: "Python Script Tool",
			description: "Runs a curated python_script job.",
			is_active: false,
			enabled: false,
			input_schema: { type: "object" },
			output_schema: { type: "object" },
			execution_location: "worker_job_system",
			required_worker_capabilities: ["docker"],
			required_trust_level: "standard",
			permission_scopes: ["jobs:create"],
			risk_level: "moderate",
			approval_policy: "operator_approval_required",
			timeout_seconds: 180,
			resource_limits: { cpu: "1" },
			implementation_version: "worker-python-script-2026-07-15",
			provenance: { source: "seed" },
			deprecation_state: "deprecated",
			immutable_manifest_hash: "sha256:tool-python-script-v1-0-0",
			binding: {
				binding_type: "job_type",
				job_type: "python_script",
			},
			created_at: "2026-07-15T13:00:00Z",
		},
	],
};

const enabledToolDetailResponse = {
	...toolDetailResponse,
	enabled: true,
};

const disabledToolDetailResponse = {
	...toolDetailResponse,
	enabled: false,
};

const toolVersionsBeforeActivation = {
	items: [
		{
			...toolVersionsResponse.items[0],
			version: "1.1.0",
			is_active: false,
			deprecation_state: "deprecated",
		},
		{
			...toolVersionsResponse.items[1],
			version: "1.0.0",
			is_active: true,
			deprecation_state: "active",
		},
	],
};

const toolVersionsAfterActivation = {
	items: [
		{
			...toolVersionsResponse.items[0],
			version: "1.1.0",
			is_active: true,
			deprecation_state: "active",
		},
		{
			...toolVersionsResponse.items[1],
			version: "1.0.0",
			is_active: false,
			deprecation_state: "deprecated",
		},
	],
};

const skillListPageOne = {
	items: [
		{
			skill_id: "code_review_basic",
			name: "Code Review Basic",
			description: "Performs structured static code review guidance.",
			skill_kind: "instruction_only",
			active_version: "1.0.0",
			enabled: true,
			imported_source_format: "native_v1",
			deprecation_state: "active",
			allowed_tool_count: 0,
			resource_count: 1,
			created_at: "2026-07-17T08:00:00Z",
		},
	],
	next_cursor: "skill-cursor-2",
};

const skillListPageTwo = {
	items: [
		{
			skill_id: "review.workflow",
			name: "Review Workflow",
			description: "Declarative multi-step guidance for review flows.",
			skill_kind: "workflow",
			active_version: "2.0.0",
			enabled: false,
			imported_source_format: "native_v1",
			deprecation_state: "deprecated",
			allowed_tool_count: 1,
			resource_count: 2,
			created_at: "2026-07-17T09:00:00Z",
		},
	],
	next_cursor: null,
};

const skillDetailResponse = {
	skill_id: "code_review_basic",
	name: "Code Review Basic",
	description: "Review code changes without execution.",
	skill_kind: "instruction_only",
	active_version: "1.0.0",
	enabled: true,
	imported_source_format: "native_v1",
	deprecation_state: "active",
	allowed_tool_count: 0,
	resource_count: 2,
	created_at: "2026-07-17T08:00:00Z",
	instructions_text:
		"# Code Review Basic\n\nTreat **all** code as untrusted.\n<img src=x onerror=alert(1)>\n",
	input_schema: {},
	output_schema: {},
	required_capabilities: [],
	permission_scopes: {
		filesystem_read_scopes: [],
		filesystem_write_scopes: [],
		network_domain_scopes: [],
		registered_tool_ids: [],
		artifact_access: { read: false, write: false },
		secret_references: [],
		worker_capability_requirements: [],
		system_impact_flags: [],
	},
	model_hints: { preferred_model_families: ["gpt", "local"] },
	examples: [{ title: "Example", description: "Review a diff" }],
	evaluation_criteria: [{ criterion_id: "findings_first", required: true }],
	compatibility_metadata: {
		supported_model_families: ["gpt", "claude", "gemini", "local"],
	},
	worker_environment_requirements: {
		required_runtime_families: ["python"],
		minimum_python_version: "3.12",
		docker_required: false,
		required_registered_worker_capabilities: ["python.safe"],
		optional_system_packages: ["git"],
		minimum_memory_mb: 512,
		minimum_disk_mb: 256,
		supported_operating_systems: ["macos", "linux"],
		architecture_constraints: ["arm64"],
		gpu_requirements: "none",
	},
	provenance: { source_type: "native", source_identifier: "core" },
	immutable_package_hash: "skill-hash-1",
	format_version: "skill-package-spec-v1",
	allowed_tools: [],
	resources: [
		{
			logical_path: "SKILL.md",
			resource_kind: "instruction",
			content_type: "text/markdown",
			size_bytes: 128,
			sha256: "a".repeat(64),
			required: true,
			executable_indicator: false,
			description: "Primary instructions",
		},
		{
			logical_path: "scripts/review.py",
			resource_kind: "script",
			content_type: "text/x-python",
			size_bytes: 256,
			sha256: "b".repeat(64),
			required: false,
			executable_indicator: true,
			description: "Inert example script",
		},
	],
};

const skillDetailWithToolResponse = {
	...skillDetailResponse,
	skill_id: "review.echo.bound",
	name: "Review Echo Bound",
	skill_kind: "executable_guidance",
	description: "May reference a registered tool without direct execution.",
	allowed_tool_count: 1,
	allowed_tools: [{ tool_id: "echo", required: true }],
};

const skillDetailMissingOptionalFieldsResponse = {
	...skillDetailResponse,
	worker_environment_requirements: {},
	resources: [
		{
			logical_path: "SKILL.md",
			resource_kind: "instruction",
			content_type: "text/markdown",
			size_bytes: 64,
			sha256: "c".repeat(64),
			required: true,
			executable_indicator: false,
		},
	],
};

const skillVersionsResponse = {
	items: [
		{
			...skillDetailResponse,
			version: "1.0.0",
			is_active: true,
			created_at: "2026-07-17T08:00:00Z",
		},
		{
			...skillDetailResponse,
			version: "0.9.0",
			skill_kind: "workflow",
			name: "Review Workflow",
			description: "Declarative multi-step guidance for review flows.",
			is_active: false,
			enabled: false,
			imported_source_format: "unknown_external",
			deprecation_state: "deprecated",
			immutable_package_hash: "skill-hash-0",
			created_at: "2026-07-16T08:00:00Z",
		},
	],
};

describe("Operator Web V1", () => {
	beforeEach(() => {
		sessionStorage.clear();
		vi.restoreAllMocks();
	});

	it("handles authentication token in session scope", async () => {
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValue(
					new Response(JSON.stringify({ items: [], next_cursor: null })),
				),
		);

		renderApp("/login");

		const input = screen.getByTestId("admin-token-input");
		await userEvent.type(input, "secret-token");
		await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

		expect(sessionStorage.getItem("personal-ai-operator-admin-token")).toBe(
			"secret-token",
		);
	});

	it("renders operator summary data", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValueOnce(
					new Response(JSON.stringify({ status: "ok", checks: { api: "ok" } })),
				)
				.mockResolvedValueOnce(
					new Response(
						JSON.stringify({
							status: "ok",
							checks: { api: "ok", database: "ok", artifact_storage: "ok" },
						}),
					),
				)
				.mockResolvedValueOnce(
					new Response(
						JSON.stringify({
							workers: {
								pending_approval: 0,
								online: 1,
								busy: 0,
								degraded: 0,
								offline: 0,
								draining: 0,
								disabled: 0,
								revoked: 0,
							},
							jobs: {
								created: 0,
								queued: 2,
								running: 1,
								completed_last_24h: 5,
								failed_last_24h: 1,
							},
							artifacts: { count: 3, total_size_bytes: 4096 },
							recent_failures: [],
							generated_at: "2026-07-16T12:00:00Z",
						}),
					),
				),
		);

		renderApp("/dashboard");

		expect(
			await screen.findByRole("heading", { name: "Dashboard" }),
		).toBeInTheDocument();
		expect(await screen.findByText("4.0 KiB")).toBeInTheDocument();
		expect(await screen.findByText("queued")).toBeInTheDocument();
	});

	it("renders worker state badges", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({
						items: [
							{
								worker_id: "worker-1",
								display_name: "M5 Primary",
								state: "busy",
								trust_level: "standard",
								reported_capabilities: ["docker"],
								approved_capabilities: ["docker"],
								effective_capabilities: ["docker"],
								allowed_job_types: ["echo"],
								max_concurrent_jobs: 1,
								active_attempt_count: 1,
								available_execution_slots: 0,
								last_heartbeat_at: "2026-07-16T12:00:00Z",
								created_at: "2026-07-16T11:00:00Z",
								approved_at: "2026-07-16T11:05:00Z",
								agent_version: "1.0.0",
							},
						],
						next_cursor: null,
					}),
				),
			),
		);

		renderApp("/workers");

		expect(await screen.findByText("busy")).toBeInTheDocument();
		expect(screen.getByText("M5 Primary")).toBeInTheDocument();
	});

	it("confirms destructive worker actions", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						worker_id: "worker-1",
						display_name: "M5 Primary",
						state: "online",
						trust_level: "standard",
						reported_capabilities: ["docker"],
						approved_capabilities: ["docker"],
						effective_capabilities: ["docker"],
						allowed_job_types: ["echo"],
						max_concurrent_jobs: 1,
						active_attempt_count: 0,
						available_execution_slots: 1,
						last_heartbeat_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T11:00:00Z",
						approved_at: "2026-07-16T11:05:00Z",
						agent_version: "1.0.0",
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						worker_id: "worker-1",
						display_name: "M5 Primary",
						state: "disabled",
						trust_level: "standard",
						reported_capabilities: ["docker"],
						approved_capabilities: ["docker"],
						effective_capabilities: ["docker"],
						allowed_job_types: ["echo"],
						max_concurrent_jobs: 1,
						active_attempt_count: 0,
						available_execution_slots: 1,
						last_heartbeat_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T11:00:00Z",
						approved_at: "2026-07-16T11:05:00Z",
						agent_version: "1.0.0",
					}),
				),
			);
		vi.stubGlobal("fetch", fetchMock);
		const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

		renderApp("/workers/worker-1");

		await userEvent.click(await screen.findByTestId("disable-worker-button"));

		expect(confirmSpy).toHaveBeenCalled();
		expect(fetchMock).toHaveBeenCalledWith(
			"/api/v1/operator/workers/worker-1/disable",
			expect.objectContaining({ method: "POST", headers: expect.any(Headers) }),
		);
	});

	it("approves a claimed pairing flow", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						items: [
							{
								pairing_id: "pair-1",
								worker_id: "worker-1",
								state: "pending",
								display_name_requested: "M1 Secondary",
								display_name_effective: null,
								reported_capabilities: ["docker", "python_script_v1"],
								approved_capabilities: [],
								allowed_job_types: [],
								trust_level: null,
								max_concurrent_jobs: 1,
								agent_version: "1.0.0",
								created_at: "2026-07-16T12:00:00Z",
								pairing_code_expires_at: "2026-07-16T12:15:00Z",
								claimed_at: "2026-07-16T12:01:00Z",
								approved_at: null,
								rejected_at: null,
								credential_delivered_at: null,
							},
						],
						next_cursor: null,
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ status: "approved" })),
			);
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/pairings");

		expect(
			await screen.findByRole("button", { name: "M1 Secondary" }),
		).toBeInTheDocument();
		await userEvent.click(screen.getByRole("button", { name: "Approve" }));

		await waitFor(() =>
			expect(fetchMock).toHaveBeenCalledWith(
				"/api/v1/worker-pairings/pair-1/approve",
				expect.objectContaining({ method: "POST" }),
			),
		);
	});

	it("creates an echo job", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ items: [], next_cursor: null })),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						job_id: "job-1",
						state: "queued",
						job_type: "echo",
					}),
				),
			);
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/jobs");

		await userEvent.type(
			await screen.findByRole("textbox", { name: /message/i }),
			"hello",
		);
		await userEvent.click(
			screen.getByRole("button", { name: "Create echo job" }),
		);

		await waitFor(() =>
			expect(fetchMock).toHaveBeenCalledWith(
				"/api/v1/jobs",
				expect.objectContaining({ method: "POST" }),
			),
		);
	});

	it("uploads and enqueues a python script job", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ items: [], next_cursor: null })),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						job_id: "draft-1",
						state: "created",
						job_type: "python_script",
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						artifact_id: "artifact-1",
						job_id: "draft-1",
						attempt_id: null,
						role: "input",
						logical_path: "main.py",
						content_type: "text/x-python",
						size_bytes: 12,
						sha256: "x",
						created_at: "2026-07-16T12:00:00Z",
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						job_id: "draft-1",
						job_type: "python_script",
						state: "queued",
						priority: 0,
						payload_summary: {},
						result: null,
						execution_profile: "python-safe-offline-v1",
						required_capabilities: ["docker", "python_script_v1"],
						required_trust_level: "standard",
						max_attempts: 2,
						available_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T12:00:00Z",
						started_at: null,
						completed_at: null,
						artifacts: [],
						attempts: [],
						audit_event_ids: [],
					}),
				),
			);
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/jobs");

		const file = new File(["print('hi')"], "main.py", {
			type: "text/x-python",
		});
		fireEvent.change(await screen.findByLabelText("Python file"), {
			target: { files: [file] },
		});
		await userEvent.type(screen.getByLabelText("Arguments"), "--alpha\nbeta");
		await userEvent.click(
			screen.getByRole("button", { name: "Upload and enqueue" }),
		);

		await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
	});

	it("renders failed job errors", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({
						job_id: "job-1",
						job_type: "python_script",
						state: "failed",
						priority: 0,
						payload_summary: { arguments_count: 0 },
						result: null,
						execution_profile: "python-safe-offline-v1",
						required_capabilities: ["docker"],
						required_trust_level: "standard",
						max_attempts: 1,
						available_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T12:00:00Z",
						started_at: "2026-07-16T12:01:00Z",
						completed_at: "2026-07-16T12:02:00Z",
						artifacts: [],
						attempts: [
							{
								attempt_id: "attempt-1",
								attempt_number: 1,
								worker_id: "worker-1",
								worker_display_name: "M5 Primary",
								state: "failed",
								lease_expires_at: null,
								started_at: "2026-07-16T12:01:00Z",
								finished_at: "2026-07-16T12:02:00Z",
								termination_reason: "failed",
								error_code: "PYTHON_SCRIPT_NON_ZERO_EXIT",
								error_message: "script failed",
							},
						],
						audit_event_ids: [],
					}),
				),
			),
		);

		renderApp("/jobs/job-1");

		expect(
			await screen.findByText(/PYTHON_SCRIPT_NON_ZERO_EXIT/),
		).toBeInTheDocument();
		expect(screen.getByText(/script failed/)).toBeInTheDocument();
	});

	it("downloads an artifact without keeping its body in app state", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const jobDetail = {
			job_id: "job-1",
			job_type: "python_script",
			state: "completed",
			priority: 0,
			payload_summary: {},
			result: null,
			execution_profile: "python-safe-offline-v1",
			required_capabilities: [],
			required_trust_level: "standard",
			max_attempts: 1,
			available_at: "2026-07-16T12:00:00Z",
			created_at: "2026-07-16T12:00:00Z",
			started_at: null,
			completed_at: null,
			artifacts: [
				{
					artifact_id: "artifact-1",
					job_id: "job-1",
					attempt_id: null,
					role: "output" as const,
					logical_path: "result.txt",
					content_type: "text/plain",
					size_bytes: 5,
					sha256: "abc",
					created_at: "2026-07-16T12:00:00Z",
				},
			],
			attempts: [],
			audit_event_ids: [],
		};
		const fetchMock = vi.fn(
			async (input: RequestInfo | URL): Promise<Response> => {
				const url = String(input);
				if (url.endsWith("/api/v1/operator/artifacts/artifact-1/download")) {
					return new Response(new Blob(["hello"]));
				}
				return new Response(JSON.stringify(jobDetail));
			},
		);
		vi.stubGlobal("fetch", fetchMock);
		const createUrlSpy = vi
			.spyOn(URL, "createObjectURL")
			.mockReturnValue("blob:test");
		vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
		const revokeSpy = vi
			.spyOn(URL, "revokeObjectURL")
			.mockImplementation(() => {});

		renderApp("/jobs/job-1");

		await userEvent.click(
			await screen.findByRole("button", { name: "Download" }),
		);

		await waitFor(() => expect(createUrlSpy).toHaveBeenCalled());
		expect(revokeSpy).toHaveBeenCalled();
	});

	it("keeps the current page and surfaces network failures", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockRejectedValue(new Error("network down")),
		);

		renderApp("/workers");

		expect(await screen.findByText("network down")).toBeInTheDocument();
		expect(
			screen.getByRole("heading", {
				name: "Workers",
			}),
		).toBeInTheDocument();
	});

	it("shows Tool Registry in navigation", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValue(
					new Response(JSON.stringify({ items: [], next_cursor: null })),
				),
		);

		renderApp("/tools");

		expect(
			await screen.findByRole("link", { name: "Tool Registry" }),
		).toHaveAttribute("href", "/tools");
	});

	it("shows Skill Registry in navigation", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValue(
					new Response(JSON.stringify({ items: [], next_cursor: null })),
				),
		);

		renderApp("/skills");

		expect(
			await screen.findByRole("link", { name: "Skill Registry" }),
		).toHaveAttribute("href", "/skills");
	});

	it("renders Tool Registry list, badges and binding summaries", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(new Response(JSON.stringify(toolListPageOne))),
		);

		renderApp("/tools");

		expect(
			await screen.findByRole("heading", { name: "Tool Registry" }),
		).toBeInTheDocument();
		expect(screen.getByText("Echo Tool")).toBeInTheDocument();
		expect(screen.getByText("tool.echo")).toBeInTheDocument();
		expect(screen.getByText("enabled")).toBeInTheDocument();
		expect(screen.getByText("1.0.0")).toBeInTheDocument();
		expect(screen.getByText("low")).toBeInTheDocument();
		expect(screen.getByText("Worker job system")).toBeInTheDocument();
		expect(screen.getByText("job_type / echo")).toBeInTheDocument();
		expect(screen.getByText("none")).toBeInTheDocument();
		expect(screen.getByText("standard")).toBeInTheDocument();
		expect(
			screen.queryByRole("button", { name: /enable|disable|activate/i }),
		).not.toBeInTheDocument();
	});

	it("supports cursor pagination in Tool Registry", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(new Response(JSON.stringify(toolListPageOne)))
			.mockResolvedValueOnce(new Response(JSON.stringify(toolListPageTwo)))
			.mockResolvedValueOnce(new Response(JSON.stringify(toolListPageOne)));
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/tools");

		expect(await screen.findByText("Echo Tool")).toBeInTheDocument();
		await userEvent.click(screen.getByRole("button", { name: "Next" }));
		expect(await screen.findByText("Python Script Tool")).toBeInTheDocument();
		expect(fetchMock).toHaveBeenCalledWith(
			"/api/v1/operator/tools?limit=25&cursor=cursor-2",
			expect.anything(),
		);
		await userEvent.click(screen.getByRole("button", { name: "Previous" }));
		expect(await screen.findByText("Echo Tool")).toBeInTheDocument();
	});

	it("renders detail, schemas and safe text content", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValue(new Response(JSON.stringify(toolDetailResponse))),
		);

		renderApp("/tools/tool.python_script");

		expect(await screen.findByText("Stable tool identity")).toBeInTheDocument();
		expect(screen.getByText("tool.python_script")).toBeInTheDocument();
		expect(
			screen.getByText("Python <strong>Script</strong> Tool"),
		).toBeInTheDocument();
		expect(
			screen.getByText(
				"<img src=x onerror=alert(1)> sandboxed python execution",
			),
		).toBeInTheDocument();
		expect(screen.queryByRole("img")).not.toBeInTheDocument();
		expect(screen.getByText("critical")).toBeInTheDocument();
		expect(screen.getByText("operator_approval_required")).toBeInTheDocument();
		expect(screen.getByText("python-safe-offline-v1")).toBeInTheDocument();
		expect(screen.getByText("docker, python_script_v1")).toBeInTheDocument();
		expect(screen.getByText("jobs:create, artifacts:read")).toBeInTheDocument();
		expect(
			screen.getByText(/sha256:tool-python-script-v1/),
		).toBeInTheDocument();
		expect(screen.getByText(/"script_artifact_id"/)).toBeInTheDocument();
		expect(screen.getByText(/"exit_code"/)).toBeInTheDocument();
		expect(
			screen.getByRole("button", { name: "Enable tool" }),
		).toBeInTheDocument();
		expect(
			screen.queryByRole("button", { name: /run tool|invoke|execute/i }),
		).not.toBeInTheDocument();
	});

	it("renders version history and active version indication", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValue(new Response(JSON.stringify(toolVersionsResponse))),
		);

		renderApp("/tools/tool.python_script/versions");

		expect(
			await screen.findByRole("heading", { name: "Tool version history" }),
		).toBeInTheDocument();
		expect(screen.getByText(/1\.1\.0/)).toBeInTheDocument();
		expect(screen.getAllByText("active").length).toBeGreaterThanOrEqual(1);
		expect(screen.getByText("inactive")).toBeInTheDocument();
		expect(screen.getByText("moderate")).toBeInTheDocument();
		expect(
			screen.getByText("job_type / python_script / python-safe-offline-v1"),
		).toBeInTheDocument();
		expect(
			screen.getByRole("button", { name: "Activate version" }),
		).toBeInTheDocument();
		expect(
			screen.queryByRole("button", { name: /run tool|invoke|execute/i }),
		).not.toBeInTheDocument();
	});

	it("shows loading and empty states for Tool Registry", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		let resolveFetch: ((response: Response) => void) | undefined;
		vi.stubGlobal(
			"fetch",
			vi.fn(
				() =>
					new Promise<Response>((resolve) => {
						resolveFetch = resolve;
					}),
			),
		);

		renderApp("/tools");

		expect(screen.getByText("Loading Tool Registry…")).toBeInTheDocument();
		resolveFetch?.(
			new Response(JSON.stringify({ items: [], next_cursor: null })),
		);
		expect(await screen.findByText("No tools registered.")).toBeInTheDocument();
	});

	it("handles auth failure on Tool Registry consistently", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(new Response("nope", { status: 401 })),
		);

		renderApp("/tools");

		expect(
			await screen.findByRole("heading", { name: "Operator Web V1" }),
		).toBeInTheDocument();
		expect(screen.getByTestId("admin-token-input")).toBeInTheDocument();
	});

	it("surfaces temporary API failures on tool detail", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockRejectedValue(new Error("temporary outage")),
		);

		renderApp("/tools/tool.echo");

		expect(await screen.findByText("temporary outage")).toBeInTheDocument();
		expect(
			screen.getByRole("heading", { name: "Tool detail" }),
		).toBeInTheDocument();
	});

	it("tolerates missing optional execution profile in version history", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValue(new Response(JSON.stringify(toolVersionsResponse))),
		);

		renderApp("/tools/tool.python_script/versions");

		expect(
			await screen.findByText("job_type / python_script"),
		).toBeInTheDocument();
	});

	it("confirms and disables a tool from detail", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify(enabledToolDetailResponse)),
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify(disabledToolDetailResponse)),
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify(disabledToolDetailResponse)),
			);
		vi.stubGlobal("fetch", fetchMock);
		const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

		renderApp("/tools/tool.python_script");

		await userEvent.click(
			await screen.findByRole("button", { name: "Disable tool" }),
		);

		expect(confirmSpy).toHaveBeenCalledWith(
			"Confirm disable for tool tool.python_script?",
		);
		expect(fetchMock).toHaveBeenCalledWith(
			"/api/v1/operator/tools/tool.python_script/disable",
			expect.objectContaining({ method: "POST", headers: expect.any(Headers) }),
		);
		expect(
			await screen.findByText("Tool tool.python_script is now disabled."),
		).toBeInTheDocument();
	});

	it("does not send a mutation request when tool confirmation is cancelled", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValue(
				new Response(JSON.stringify(enabledToolDetailResponse)),
			);
		vi.stubGlobal("fetch", fetchMock);
		vi.spyOn(window, "confirm").mockReturnValue(false);

		renderApp("/tools/tool.python_script");

		await userEvent.click(
			await screen.findByRole("button", { name: "Disable tool" }),
		);

		expect(fetchMock).toHaveBeenCalledTimes(1);
	});

	it("disables mutation controls while a tool mutation is pending", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		let resolveMutation: ((response: Response) => void) | undefined;
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify(enabledToolDetailResponse)),
			)
			.mockImplementationOnce(
				() =>
					new Promise<Response>((resolve) => {
						resolveMutation = resolve;
					}),
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify(disabledToolDetailResponse)),
			);
		vi.stubGlobal("fetch", fetchMock);
		vi.spyOn(window, "confirm").mockReturnValue(true);

		renderApp("/tools/tool.python_script");

		const button = await screen.findByRole("button", { name: "Disable tool" });
		await userEvent.click(button);

		expect(screen.getByRole("button", { name: "Disabling…" })).toBeDisabled();
		await userEvent.click(screen.getByRole("button", { name: "Disabling…" }));
		expect(fetchMock).toHaveBeenCalledTimes(2);

		resolveMutation?.(new Response(JSON.stringify(disabledToolDetailResponse)));
		expect(
			await screen.findByText("Tool tool.python_script is now disabled."),
		).toBeInTheDocument();
	});

	it("renders activation success and refreshes the active-version indicator", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify(toolVersionsBeforeActivation)),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						...toolDetailResponse,
						active_version: "1.1.0",
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify(toolVersionsAfterActivation)),
			);
		vi.stubGlobal("fetch", fetchMock);
		vi.spyOn(window, "confirm").mockReturnValue(true);

		renderApp("/tools/tool.python_script/versions");

		await userEvent.click(
			await screen.findByRole("button", { name: "Activate version" }),
		);

		expect(fetchMock).toHaveBeenCalledWith(
			"/api/v1/operator/tools/tool.python_script/activate-version",
			expect.objectContaining({ method: "POST", headers: expect.any(Headers) }),
		);
		expect(
			await screen.findByText("Active version updated to 1.1.0."),
		).toBeInTheDocument();
		expect(screen.getAllByText("active").length).toBeGreaterThanOrEqual(1);
	});

	it("renders tool mutation errors without optimistic success", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify(toolVersionsBeforeActivation)),
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ detail: "tool version not found" }), {
					status: 404,
					statusText: "Not Found",
				}),
			);
		vi.stubGlobal("fetch", fetchMock);
		vi.spyOn(window, "confirm").mockReturnValue(true);

		renderApp("/tools/tool.python_script/versions");

		await userEvent.click(
			await screen.findByRole("button", { name: "Activate version" }),
		);

		expect(
			await screen.findByText("tool version not found"),
		).toBeInTheDocument();
		expect(
			screen.queryByText("Active version updated to 1.1.0."),
		).not.toBeInTheDocument();
	});

	it("renders Skill Registry list and seed skill metadata", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(new Response(JSON.stringify(skillListPageOne))),
		);

		renderApp("/skills");

		expect(
			await screen.findByRole("heading", { name: "Skill Registry" }),
		).toBeInTheDocument();
		expect(screen.getByText("Code Review Basic")).toBeInTheDocument();
		expect(screen.getByText("code_review_basic")).toBeInTheDocument();
		expect(screen.getByText("instruction_only")).toBeInTheDocument();
		expect(screen.getByText("guidance only")).toBeInTheDocument();
		expect(screen.getByText("1.0.0")).toBeInTheDocument();
		expect(screen.getByText("native_v1")).toBeInTheDocument();
		expect(screen.getByText("active")).toBeInTheDocument();
		expect(screen.getByText("enabled")).toBeInTheDocument();
		expect(screen.getByText("Performs structured static code review guidance.")).toBeInTheDocument();
		expect(
			screen.queryByRole("button", { name: /enable|disable|activate|install|review|execute/i }),
		).not.toBeInTheDocument();
	});

	it("supports cursor pagination in Skill Registry", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(new Response(JSON.stringify(skillListPageOne)))
			.mockResolvedValueOnce(new Response(JSON.stringify(skillListPageTwo)))
			.mockResolvedValueOnce(new Response(JSON.stringify(skillListPageOne)));
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/skills");

		expect(await screen.findByText("Code Review Basic")).toBeInTheDocument();
		await userEvent.click(screen.getByRole("button", { name: "Next" }));
		expect(await screen.findByText("Review Workflow")).toBeInTheDocument();
		expect(fetchMock).toHaveBeenCalledWith(
			"/api/v1/operator/skills?limit=25&cursor=skill-cursor-2",
			expect.anything(),
		);
		await userEvent.click(screen.getByRole("button", { name: "Previous" }));
		expect(await screen.findByText("Code Review Basic")).toBeInTheDocument();
	});

	it("renders Skill detail with plain-text instructions and safe JSON sections", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(new Response(JSON.stringify(skillDetailResponse))),
		);

		renderApp("/skills/code_review_basic");

		expect(await screen.findByText("Skill Definition")).toBeInTheDocument();
		expect(screen.getByText("code_review_basic")).toBeInTheDocument();
		expect(screen.getByText("Review code changes without execution.")).toBeInTheDocument();
		expect(screen.getByText("skill-package-spec-v1")).toBeInTheDocument();
		expect(screen.getByText("skill-hash-1")).toBeInTheDocument();
		expect(screen.getByText(/Treat \*\*all\*\* code as untrusted\./)).toBeInTheDocument();
		expect(
			screen.getByText(/<img src=x onerror=alert\(1\)>/),
		).toBeInTheDocument();
		expect(screen.queryByRole("img")).not.toBeInTheDocument();
		expect(screen.getByText(/"preferred_model_families"/)).toBeInTheDocument();
		expect(screen.getByText(/"artifact_access"/)).toBeInTheDocument();
		expect(screen.getByText("No allowed tools declared.")).toBeInTheDocument();
		expect(screen.getByText("scripts/review.py")).toBeInTheDocument();
		expect(screen.getByText("Some resources carry an executable indicator, but they remain inert and cannot execute through Skill Registry V1B.")).toBeInTheDocument();
		expect(screen.getByText("python")).toBeInTheDocument();
		expect(screen.getByText("3.12")).toBeInTheDocument();
		expect(screen.getByText("not required")).toBeInTheDocument();
		expect(
			screen.queryByRole("button", { name: /enable|disable|activate|install|review|execute/i }),
		).not.toBeInTheDocument();
	});

	it("renders Skill detail allowed tools and kind badge text", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify(skillDetailWithToolResponse)),
			),
		);

		renderApp("/skills/review.echo.bound");

		expect(await screen.findByText("executable_guidance")).toBeInTheDocument();
		expect(
			screen.getByText(
				"may reference registered tools but has no direct execution authority",
			),
		).toBeInTheDocument();
		expect(screen.getByText("echo")).toBeInTheDocument();
		expect(screen.getAllByText("yes").length).toBeGreaterThanOrEqual(1);
	});

	it("renders Skill version history with active indicator", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(new Response(JSON.stringify(skillVersionsResponse))),
		);

		renderApp("/skills/code_review_basic/versions");

		expect(
			await screen.findByRole("heading", { name: "Skill version history" }),
		).toBeInTheDocument();
		expect(screen.getByText("skill-hash-1")).toBeInTheDocument();
		expect(screen.getByText("skill-hash-0")).toBeInTheDocument();
		expect(screen.getAllByText("active").length).toBeGreaterThanOrEqual(1);
		expect(screen.getByText("inactive")).toBeInTheDocument();
		expect(screen.getByText("unknown_external")).toBeInTheDocument();
		expect(screen.getByText("workflow")).toBeInTheDocument();
		expect(
			screen.queryByRole("button", { name: /activate|enable|disable|install|review|execute/i }),
		).not.toBeInTheDocument();
	});

	it("shows loading and empty states for Skill Registry", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		let resolveFetch: ((response: Response) => void) | undefined;
		vi.stubGlobal(
			"fetch",
			vi.fn(
				() =>
					new Promise<Response>((resolve) => {
						resolveFetch = resolve;
					}),
			),
		);

		renderApp("/skills");

		expect(screen.getByText("Loading Skill Registry…")).toBeInTheDocument();
		resolveFetch?.(
			new Response(JSON.stringify({ items: [], next_cursor: null })),
		);
		expect(await screen.findByText("No skills registered.")).toBeInTheDocument();
	});

	it("handles auth failure on Skill Registry consistently", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(new Response("nope", { status: 401 })),
		);

		renderApp("/skills");

		expect(
			await screen.findByRole("heading", { name: "Operator Web V1" }),
		).toBeInTheDocument();
		expect(screen.getByTestId("admin-token-input")).toBeInTheDocument();
	});

	it("surfaces temporary API failures on Skill detail", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockRejectedValue(new Error("temporary outage")),
		);

		renderApp("/skills/code_review_basic");

		expect(await screen.findByText("temporary outage")).toBeInTheDocument();
		expect(
			screen.getByRole("heading", { name: "Skill detail" }),
		).toBeInTheDocument();
	});

	it("handles missing optional Worker Agent metadata safely", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify(skillDetailMissingOptionalFieldsResponse)),
			),
		);

		renderApp("/skills/code_review_basic");

		expect(await screen.findByText("Worker Requirements")).toBeInTheDocument();
		expect(screen.getAllByText("none").length).toBeGreaterThanOrEqual(8);
		expect(screen.queryByText("/Users/")).not.toBeInTheDocument();
	});
});
