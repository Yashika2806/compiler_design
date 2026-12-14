# Smart Contract Vulnerability Detector

A static analysis tool designed to identify potential security vulnerabilities in Solidity smart contracts through source-code analysis, compiler-based processing, and rule-based vulnerability detection.

## Overview

The **Smart Contract Vulnerability Detector** is a security-focused development project that aims to analyze Solidity smart contracts and identify common security weaknesses before deployment.

The system processes smart contract source code, examines its structure and execution-related patterns, and applies predefined vulnerability detection rules to identify potentially unsafe coding practices.

It generates structured vulnerability reports containing the vulnerability type, severity, affected code location, explanation, and recommended remediation.

The project combines concepts from **Blockchain Technology, Compiler Design, and Cybersecurity** to demonstrate how static analysis can contribute to smart contract security.

## Key Features

- **Solidity Source Code Analysis:** Accepts Solidity smart contract code for security analysis.
- **Compiler-Based Processing:** Uses lexical and syntactic analysis as part of the source-code processing pipeline.
- **Rule-Based Vulnerability Detection:** Identifies potentially insecure coding patterns using predefined detection rules.
- **Severity Classification:** Categorizes identified vulnerabilities according to their severity.
- **Code-Level Reporting:** Provides information about the affected source-code location.
- **Security Recommendations:** Provides explanations and suggested fixes for detected vulnerabilities.
- **Interactive Dashboard:** Provides a frontend interface for analyzing contracts and viewing results.
- **Analysis History:** Includes a dedicated interface for accessing previous analysis results.

## Vulnerabilities Covered

The detector includes rules targeting common Solidity security weaknesses, including:

| Vulnerability | Description |
|---|---|
| Reentrancy | Identifies potentially unsafe external-call patterns. |
| `tx.origin` Authorization | Detects insecure authorization practices using `tx.origin`. |
| `selfdestruct` | Identifies potentially dangerous contract-destruction operations. |
| Insecure Randomness | Detects potentially predictable randomness generation. |
| Delegatecall-Related Risks | Includes the `SC-DELEGATECALL-001` detection rule. |

*Detection coverage depends on the implemented rules and analysis phases.*

## System Architecture

The project follows a modular architecture with separate frontend and backend components.

### Analysis Pipeline

1. **Input:** Solidity source code is pasted or uploaded through the frontend.
2. **API Processing:** The backend receives the source code through the FastAPI application.
3. **Lexical Analysis:** Source code is processed into tokens.
4. **Syntax Analysis:** The parser examines the code structure and builds an Abstract Syntax Tree (AST).
5. **Semantic Analysis:** The code is examined for relevant semantic properties.
6. **Vulnerability Detection:** Predefined security rules inspect the analyzed source code.
7. **Risk Assessment:** Findings are processed for severity and risk classification.
8. **Report Generation:** The results are returned to the frontend with vulnerability details and remediation suggestions.

### Architecture Flow

```text
       Solidity Smart Contract
                 |
                 v
          React Frontend
                 |
                 v
            FastAPI
                 |
                 v
         Lexical Analyzer
                 |
                 v
          Syntax Parser
                 |
                 v
         Semantic Analyzer
                 |
                 v
      Vulnerability Detection
                 |
                 v
          Risk Assessment
                 |
                 v
        Report Generation
                 |
                 v
       Results Dashboard
```

## Technology Stack

| Component | Technologies |
|---|---|
| Frontend | React.js, Vite |
| Backend | Python, FastAPI |
| Programming Languages | Python, JavaScript, Solidity |
| Analysis | Compiler Design, Static Analysis |
| Detection Engine | Rule-Based Vulnerability Detection |
| API Communication | REST API |
| UI Components | React Components, CSS |

## Project Structure

```text
Smart-Contract-Vulnerability-Detector/
│
├── backend/
│   ├── api/
│   ├── compiler/
│   ├── reporting/
│   ├── rules/
│   ├── scoring/
│   ├── tests/
│   └── samples/
│
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   ├── pages/
│   │   └── ...
│   └── ...
│
└── README.md
```

## Getting Started

### Prerequisites

- Python 3.10+
- Node.js and npm
- Git

### 1. Clone the Repository

```bash
git clone <YOUR_GITHUB_REPOSITORY_URL>
cd <YOUR_PROJECT_FOLDER>
```

### 2. Set Up the Backend

```bash
cd backend
python -m venv venv
```

Activate the virtual environment.

**Windows:**

```bash
venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the FastAPI server using the project's configured entry point.

### 3. Set Up the Frontend

Open another terminal:

```bash
cd frontend
npm install
npm run dev
```

Open the local URL displayed by Vite in your browser.

*Note: Confirm the actual backend entry point and dependency-file locations against the current repository before publishing these commands.*

## Example Use Case

A developer submits a Solidity smart contract containing potentially vulnerable code.

The detector:

1. Processes the submitted source code.
2. Examines relevant code patterns.
3. Applies the configured security detection rules.
4. Identifies potential vulnerabilities.
5. Generates a report containing findings, severity, affected lines, explanations, and suggested fixes.

## Learning Outcomes

This project provides practical exposure to:

- Compiler Design and the stages of source-code processing.
- Blockchain and Solidity smart contract security.
- Static code analysis and vulnerability detection.
- Rule-based security analysis.
- Backend API development using FastAPI.
- Frontend development using React and Vite.
- Modular software architecture and component integration.

## Future Enhancements

- Expand vulnerability detection coverage.
- Improve semantic analysis and AST-based detection.
- Enhance vulnerability scoring and prioritization.
- Improve detection accuracy and reduce false positives.
- Extend automated security reporting.
- Optimize analysis performance for larger contracts.

## Project Focus

**Domain:** Blockchain Security | Smart Contract Auditing | Cybersecurity

**Objective:** To develop a modular static analysis system that helps identify potential Solidity smart contract vulnerabilities and provides actionable security insights.

---

**Developed as an academic project with a focus on Compiler Design, Blockchain Technology, and Cybersecurity.**
