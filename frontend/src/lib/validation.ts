import { z } from 'zod';

// Auth Schemas
export const loginSchema = z.object({
  username: z.string().min(3, 'Username must be at least 3 characters'),
  password: z.string().min(6, 'Password must be at least 6 characters'),
});

export const registerSchema = z.object({
  username: z.string().min(3, 'Username must be at least 3 characters'),
  email: z.string().email('Invalid email address'),
  password: z
    .string()
    .min(10, 'Password must be at least 10 characters')
    .max(128, 'Password must be at most 128 characters')
    .regex(/[A-Za-z]/, 'Password must contain a letter')
    .regex(/[0-9]/, 'Password must contain a number'),
  confirmPassword: z.string(),
}).refine((data) => data.password === data.confirmPassword, {
  message: 'Passwords do not match',
  path: ['confirmPassword'],
});

// Market Schemas
export const symbolSchema = z.string()
  .min(1, 'Symbol is required')
  .regex(/^[A-Z0-9.\-]+$/, 'Invalid symbol format');

export const dateSchema = z.string()
  .regex(/^\d{4}-\d{2}-\d{2}$/, 'Date must be in YYYY-MM-DD format');

export const intervalSchema = z.enum(['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M']);

// Backtest Schemas
export const backtestSchema = z.object({
  name: z.string().min(1, 'Name is required'),
  engine: z.string().min(1, 'Engine is required'),
  strategy: z.string().min(1, 'Strategy is required'),
  start_date: dateSchema,
  end_date: dateSchema,
  initial_capital: z.number().positive('Initial capital must be positive'),
  assets: z.array(z.string()).min(1, 'At least one asset is required'),
  params: z.record(z.any()).optional(),
});

// Agent Schemas
export const agentCreateSchema = z.object({
  name: z.string().min(1, 'Name is required'),
  agent_type: z.string().min(1, 'Agent type is required'),
  config: z.record(z.any()).optional(),
  auto_start: z.boolean().optional(),
});

export const agentConfigSchema = z.object({
  llm_provider: z.enum(['openai', 'anthropic', 'deepseek', 'groq']).optional(),
  model: z.string().optional(),
  tickers: z.array(z.string()).optional(),
  risk_tolerance: z.enum(['low', 'medium', 'high']).optional(),
  show_reasoning: z.boolean().optional(),
});

// Sentiment Schemas
export const sentimentSchema = z.object({
  asset: symbolSchema,
  text: z.string().min(1, 'Text is required'),
  source: z.string().optional().default('user_input'),
});

// Portfolio Schemas
export const portfolioOptimizationSchema = z.object({
  method: z.enum(['mean_variance', 'hrp', 'black_litterman']),
  assets: z.array(z.string()).min(1, 'At least one asset is required'),
  start_date: dateSchema,
  end_date: dateSchema,
  risk_free_rate: z.number().min(0).max(1).optional().default(0.02),
  target_return: z.number().optional(),
  views: z.record(z.number()).optional(),
  view_confidences: z.array(z.number()).optional(),
});

// Settings Schemas
export const preferencesSchema = z.object({
  risk_tolerance: z.enum(['low', 'medium', 'high']).optional(),
  default_agent: z.string().optional(),
  daily_loss_limit: z.number().min(0).optional(),
  max_position_pct: z.number().min(0).max(100).optional(),
  theme: z.enum(['dark', 'light']).optional(),
  notifications: z.object({
    email: z.boolean().optional(),
    telegram: z.boolean().optional(),
    push: z.boolean().optional(),
  }).optional(),
});

// Validation helper
export function validate<T>(schema: z.ZodSchema<T>, data: unknown): { valid: boolean; data?: T; errors?: string[] } {
  try {
    const result = schema.parse(data);
    return { valid: true, data: result };
  } catch (error) {
    if (error instanceof z.ZodError) {
      return { valid: false, errors: error.errors.map((e) => e.message) };
    }
    return { valid: false, errors: ['Validation failed'] };
  }
}

// Sanitization helpers
export function sanitizeSymbol(symbol: string): string {
  return symbol.toUpperCase().trim().replace(/[^A-Z0-9.\-]/g, '');
}

export function sanitizeText(text: string): string {
  return text.trim().replace(/\s+/g, ' ');
}

export function sanitizeNumber(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}