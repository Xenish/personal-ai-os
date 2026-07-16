import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { OperatorWebApp } from "./app";
import "./styles.css";

const rootElement = document.getElementById("root");

if (!rootElement) {
	throw new Error("Root element #root was not found");
}

ReactDOM.createRoot(rootElement).render(
	<React.StrictMode>
		<BrowserRouter basename="/operator">
			<OperatorWebApp />
		</BrowserRouter>
	</React.StrictMode>,
);
