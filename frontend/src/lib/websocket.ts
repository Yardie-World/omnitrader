export type WebSocketMessage = {
  type: 'ping' | 'pong' | 'data' | 'error' | 'subscribed';
  data?: any;
  symbols?: string[];
  status?: string;
  error?: string;
};

export class WebSocketClient {
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private reconnectAttempts: number = 0;
  private readonly maxReconnectAttempts: number = 10;
  private readonly reconnectDelay: number = 3000;
  private isManualClose: boolean = false;
  private subscriptions: string[] = [];

  constructor(
    private url: string,
    private onMessage: (data: WebSocketMessage) => void,
    private onConnect?: () => void,
    private onDisconnect?: () => void,
    private onError?: (error: Event) => void
  ) {}

  connect(): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      return;
    }

    this.isManualClose = false;
    const wsUrl = this.url;

    try {
      this.ws = new WebSocket(wsUrl);
      this.ws.onopen = this.handleOpen.bind(this);
      this.ws.onmessage = this.handleMessage.bind(this);
      this.ws.onclose = this.handleClose.bind(this);
      this.ws.onerror = this.handleError.bind(this);
    } catch (error) {
      console.error('WebSocket connection failed:', error);
      this.scheduleReconnect();
    }
  }

  private handleOpen(): void {
    console.log('WebSocket connected');
    this.reconnectAttempts = 0;

    // Resubscribe to previous subscriptions
    if (this.subscriptions.length > 0) {
      this.send({
        action: 'subscribe',
        symbols: this.subscriptions,
      });
    }

    this.onConnect?.();
  }

  private handleMessage(event: MessageEvent): void {
    try {
      const data = JSON.parse(event.data) as WebSocketMessage;
      this.onMessage(data);
    } catch (error) {
      console.error('Failed to parse WebSocket message:', error);
    }
  }

  private handleClose(): void {
    console.log('WebSocket disconnected');
    this.onDisconnect?.();

    if (!this.isManualClose) {
      this.scheduleReconnect();
    }
  }

  private handleError(error: Event): void {
    console.error('WebSocket error:', error);
    this.onError?.(error);
  }

  private scheduleReconnect(): void {
    if (this.isManualClose) return;

    if (this.reconnectAttempts >= this.maxReconnectAttempts) {
      console.error('Max reconnect attempts reached');
      return;
    }

    this.reconnectAttempts++;
    const delay = Math.min(this.reconnectDelay * Math.pow(1.5, this.reconnectAttempts - 1), 30000);

    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
    }

    console.log(`Reconnecting in ${delay}ms (attempt ${this.reconnectAttempts})`);
    this.reconnectTimer = window.setTimeout(() => {
      this.connect();
    }, delay);
  }

  send(data: any): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(data));
    } else {
      console.warn('WebSocket not connected, message queued');
      // Could implement a queue here if needed
    }
  }

  subscribe(symbols: string[]): void {
    this.subscriptions = [...new Set([...this.subscriptions, ...symbols])];
    this.send({
      action: 'subscribe',
      symbols: this.subscriptions,
    });
  }

  unsubscribe(symbols: string[]): void {
    this.subscriptions = this.subscriptions.filter((s) => !symbols.includes(s));
    // Always re-send the full list (even when empty) so the server clears its
    // subscription; the old guard left the server subscribed after the last
    // symbol was removed.
    this.send({
      action: 'subscribe',
      symbols: this.subscriptions,
    });
  }

  setHandlers(handlers: {
    onMessage?: (data: WebSocketMessage) => void;
    onConnect?: () => void;
    onDisconnect?: () => void;
    onError?: (error: Event) => void;
  }): void {
    if (handlers.onMessage) this.onMessage = handlers.onMessage;
    if (handlers.onConnect) this.onConnect = handlers.onConnect;
    if (handlers.onDisconnect) this.onDisconnect = handlers.onDisconnect;
    if (handlers.onError) this.onError = handlers.onError;
  }

  ping(): void {
    this.send({ action: 'ping' });
  }

  disconnect(): void {
    this.isManualClose = true;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
    this.subscriptions = [];
  }

  get isConnected(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  get readyState(): number {
    return this.ws?.readyState ?? WebSocket.CLOSED;
  }
}

// Singleton instance factory
let wsInstance: WebSocketClient | null = null;

export function getWebSocketClient(
  url: string,
  onMessage: (data: WebSocketMessage) => void,
  onConnect?: () => void,
  onDisconnect?: () => void,
  onError?: (error: Event) => void
): WebSocketClient {
  if (!wsInstance) {
    wsInstance = new WebSocketClient(url, onMessage, onConnect, onDisconnect, onError);
  } else {
    // Reuse the existing client instead of orphaning it (and its socket/timer)
    // whenever it is momentarily disconnected.
    wsInstance.setHandlers({ onMessage, onConnect, onDisconnect, onError });
  }
  return wsInstance;
}

export default WebSocketClient;