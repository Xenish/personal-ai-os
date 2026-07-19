import React from "react";
import ReactDOM from "react-dom/client";

import { WorkerAgentDesktopApp } from "./app";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
	<React.StrictMode>
		<WorkerAgentDesktopApp />
	</React.StrictMode>,
);
