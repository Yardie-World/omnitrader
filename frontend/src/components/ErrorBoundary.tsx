import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertTriangle, RefreshCw } from 'lucide-react';

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
}

/**
 * Last-resort UI boundary: a rendering exception in one page must not leave a
 * blank white screen. The details are logged to the console only — never
 * rendered as raw stack traces to the user.
 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // eslint-disable-next-line no-console
    console.error('OmniTrader UI error boundary caught an error', error, info.componentStack);
  }

  render(): ReactNode {
    if (!this.state.hasError) return this.props.children;
    return (
      <div
        role="alert"
        className="flex min-h-screen flex-col items-center justify-center gap-4 bg-base p-6 text-center"
      >
        <div className="flex h-12 w-12 items-center justify-center rounded-full border border-warning/40 bg-warning/10">
          <AlertTriangle size={22} className="text-warning" aria-hidden="true" />
        </div>
        <div className="max-w-md space-y-1">
          <h1 className="text-lg font-semibold text-gray-100">Something went wrong in the interface</h1>
          <p className="text-sm text-gray-400">
            The page hit an unexpected rendering error. Your account and paper-trading state are unaffected.
            Reload to continue.
          </p>
        </div>
        <div className="flex flex-wrap items-center justify-center gap-2">
          <button
            type="button"
            onClick={() => {
              this.setState({ hasError: false });
            }}
            className="rounded-lg border border-border bg-surface px-3 py-2 text-sm font-medium text-gray-200 hover:bg-elevated"
          >
            Try again
          </button>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-2 text-sm font-semibold text-white hover:opacity-90"
          >
            <RefreshCw size={14} aria-hidden="true" /> Reload app
          </button>
        </div>
      </div>
    );
  }
}
