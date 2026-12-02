import { createOpenAI } from "@ai-sdk/openai";
import { APICallError, generateText } from "ai";
import { NextResponse } from "next/server";
import { z } from "zod";

export const runtime = "nodejs";
// Platform limit. Every model call must finish inside this budget, so no new call starts after TIME_BUDGET_MS.
export const maxDuration = 60;
const TIME_BUDGET_MS = 45_000;
// Sequential batches of two topics: more topics than this cannot finish inside maxDuration.
const MAX_EXAM_TOPICS = 6;
// Groq's tokens-per-minute cap for the key (free tier: 8,000 for gpt-oss-120b). Set GROQ_TOKENS_PER_MINUTE to match your tier.
// A request counts its prompt plus its max output tokens, so any single request above this is never sent.
const TOKENS_PER_MINUTE = Number(process.env.GROQ_TOKENS_PER_MINUTE) || 6000;

const requestSchema = z.object({
  documentIds: z.array(z.string().min(1)).min(1).max(10),
  questionsPerTopic: z.number().int().min(5).max(10).default(5),
  weakTopics: z.array(z.string().min(1).max(160)).max(20).default([]),
});

// page and score may be missing or null from the backend; they are normalised before use.
const chunkSchema = z.object({
  chunk_id: z.string().min(1),
  document_id: z.string().min(1),
  document: z.string(),
  page: z.number().nullish(),
  score: z.number().nullish(),
  content: z.string(),
});
type RetrievedChunk = z.infer<typeof chunkSchema>;

const questionSchema = z.object({
  prompt: z.string().min(1).max(2000),
  options: z.array(z.string().min(1).max(500)).length(4).refine(
    (options) => new Set(options).size === 4,
    "Each answer option must be distinct.",
  ),
  correctIndex: z.number().int().min(0).max(3),
  explanation: z.string().min(1).max(3000),
  sourceIndex: z.number().int().min(1).max(4),
});

const topicPlanSchema = z.object({
  title: z.string().min(1),
  topics: z.array(z.string().min(1)).min(1),
});

// Each question is validated on its own, so one malformed question does not discard the whole batch.
const batchResponseSchema = z.object({
  questionsByTopic: z.array(z.object({
    topic: z.string(),
    questions: z.array(z.unknown()),
  })).min(1),
});

const examSchema = z.object({
  title: z.string().min(1).max(160),
  questions: z.array(z.object({
    topic: z.string().min(1).max(120),
    prompt: z.string().min(1).max(2000),
    options: z.array(z.string().min(1).max(500)).length(4).refine(
      (options) => new Set(options).size === 4,
      "Each answer option must be distinct.",
    ),
    correctIndex: z.number().int().min(0).max(3),
    explanation: z.string().min(1).max(3000),
    source: z.object({
      chunk_id: z.string().min(1),
      document_id: z.string().min(1),
      document: z.string().min(1),
      page: z.number().int().nonnegative(),
      score: z.number(),
    }),
  })).min(5).max(500),
});
type ExamQuestion = z.infer<typeof examSchema>["questions"][number];

/** The model replied, but not with usable content (empty, truncated, or wrong shape). */
class ModelOutputError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ModelOutputError";
  }
}

function apiBaseUrl(request: Request) {
  return (process.env.STUDYRAG_API_URL || new URL(request.url).origin).replace(/\/+$/, "");
}

function providerErrorCode(error: unknown) {
  if (!APICallError.isInstance(error) || !error.responseBody) return undefined;
  try {
    const body = JSON.parse(error.responseBody);
    const code = body?.error?.code;
    return typeof code === "string" && /^[A-Za-z0-9_.-]{1,80}$/.test(code) ? code : undefined;
  } catch {
    return undefined;
  }
}

function isRateLimitError(error: unknown) {
  return APICallError.isInstance(error) && (
    error.statusCode === 429 || providerErrorCode(error) === "rate_limit_exceeded"
  );
}

/** How long the provider asked us to wait: Retry-After header, or "try again in 2m1.5s" in the message. */
function retryDelayMs(error: unknown): number | undefined {
  if (!APICallError.isInstance(error)) return undefined;
  const header = error.responseHeaders?.["retry-after"];
  if (header && /^\d+(\.\d+)?$/.test(header)) return Math.ceil(Number(header) * 1000);
  const match = error.message.match(/try again in (?:(\d+(?:\.\d+)?)m)?(?:(\d+(?:\.\d+)?)s)?/i);
  if (!match || (!match[1] && !match[2])) return undefined;
  return Math.ceil((Number(match[1] ?? 0) * 60 + Number(match[2] ?? 0)) * 1000);
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Matches topic names despite case, punctuation, or "&" vs "and" differences from the model. */
function normalizeTopic(value: string) {
  return value
    .toLocaleLowerCase()
    .replace(/&/g, " and ")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

function parseModelJson(text: string): unknown {
  const trimmed = text.trim();
  if (!trimmed) throw new ModelOutputError("The model returned an empty response.");
  const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)\s*```/i);
  const content = (fenced?.[1] || trimmed).trim();
  const start = content.indexOf("{");
  const end = content.lastIndexOf("}");
  if (start < 0 || end < start) throw new ModelOutputError("The model did not return a JSON object.");
  try {
    return JSON.parse(content.slice(start, end + 1));
  } catch {
    throw new ModelOutputError("The model returned malformed JSON.");
  }
}

/** Spreads the chunk budget across documents so one long document does not crowd out the others. */
function selectChunksAcrossDocuments(chunks: RetrievedChunk[], limit: number) {
  const grouped = new Map<string, RetrievedChunk[]>();
  for (const chunk of chunks) {
    const group = grouped.get(chunk.document_id) || [];
    group.push(chunk);
    grouped.set(chunk.document_id, group);
  }
  const groups = [...grouped.values()];
  const selected: RetrievedChunk[] = [];
  for (let offset = 0; selected.length < limit; offset++) {
    let found = false;
    for (const group of groups) {
      if (offset < group.length) {
        selected.push(group[offset]);
        found = true;
        if (selected.length === limit) break;
      }
    }
    if (!found) break;
  }
  return selected;
}

function buildSourceContext(chunks: RetrievedChunk[], maxChunkCharacters: number) {
  return chunks.map((chunk) =>
    `CHUNK ${chunk.chunk_id}\nDocument: ${chunk.document}\nPage: ${chunk.page ?? 0}\nContent:\n${chunk.content.slice(0, maxChunkCharacters)}`
  ).join("\n\n---\n\n");
}

function buildTopicContext(topic: string, chunks: RetrievedChunk[], maxChunkCharacters: number) {
  return [
    `TOPIC: ${topic}`,
    ...chunks.map((chunk, index) =>
      `SOURCE ${index + 1}\nDocument: ${chunk.document}\nPage: ${chunk.page ?? 0}\nContent:\n${chunk.content.slice(0, maxChunkCharacters)}`
    ),
  ].join("\n\n");
}

/** Picks passages that share words with the topic. Falls back to spread-out chunks when nothing matches. */
function selectTopicChunks(chunks: RetrievedChunk[], topic: string, limit: number) {
  const stopWords = new Set(["and", "are", "for", "from", "into", "its", "that", "the", "this", "through", "with"]);
  const terms = new Set(
    (topic.match(/[\p{L}\p{N}]+/gu) || [])
      .map((term) => term.toLocaleLowerCase())
      .filter((term) => term.length > 2 && !stopWords.has(term)),
  );
  const ranked = chunks.map((chunk) => {
    const text = `${chunk.document} ${chunk.content}`.toLocaleLowerCase();
    const score = [...terms].reduce((total, term) => total + (text.includes(term) ? 1 : 0), 0);
    return { chunk, score };
  }).filter((item) => item.score > 0)
    .sort((left, right) => right.score - left.score)
    .map((item) => item.chunk);
  return ranked.length ? ranked.slice(0, limit) : selectChunksAcrossDocuments(chunks, limit);
}

function generationFailure(error: unknown) {
  const errorName = error instanceof Error ? error.name : "UnknownError";
  const statusCode = APICallError.isInstance(error) ? error.statusCode : undefined;
  const statusLabel = statusCode ? `, HTTP ${statusCode}` : "";
  const providerCode = providerErrorCode(error);
  const rateLimitHint = statusCode === 429 || providerCode === "rate_limit_exceeded"
    ? " Groq's rate limit was reached; wait a minute and try again, or choose fewer documents."
    : statusCode === 413
      ? " The request exceeded Groq's token limit; select fewer documents or questions per topic."
      : "";
  return NextResponse.json(
    {
      detail: `Exam generation failed (${errorName}${statusLabel}${providerCode ? `, provider code ${providerCode}` : ""}).${rateLimitHint} Check GROQ_API_KEY, model access, and the Next.js server output.`,
    },
    { status: 502 },
  );
}

async function backendRequest(request: Request, path: string, init: RequestInit = {}) {
  const cookie = request.headers.get("cookie");
  return fetch(`${apiBaseUrl(request)}${path}`, {
    ...init,
    headers: {
      ...(init.body ? { "content-type": "application/json" } : {}),
      ...(cookie ? { cookie } : {}),
      ...init.headers,
    },
    cache: "no-store",
  });
}

type GenerationPlan<T> = {
  label: string;
  modelId: string;
  prompt: string;
  maxOutputTokens: number;
  parse: (text: string) => T;
};

/**
 * Tries each plan in order. Stops at the first valid result. Auth errors abort immediately.
 * A rate limit is retried once after the provider's own wait time, if that fits the time budget.
 */
async function generateWithRecovery<T>(
  groq: ReturnType<typeof createOpenAI>,
  plans: GenerationPlan<T>[],
  deadline: number,
): Promise<T> {
  let lastError: unknown = new Error("No generation attempt was made.");
  for (const plan of plans) {
    let rateLimitRetried = false;
    // Estimate before sending: about 3 characters per token is a safe overestimate for English text.
    const estimatedTokens = Math.ceil(plan.prompt.length / 3) + plan.maxOutputTokens;
    if (estimatedTokens > TOKENS_PER_MINUTE) {
      lastError = new Error(`A ${estimatedTokens}-token request exceeds the ${TOKENS_PER_MINUTE} tokens-per-minute limit.`);
      console.error(`${plan.label} skipped`, { modelId: plan.modelId, estimatedTokens });
      continue;
    }
    for (;;) {
      if (Date.now() >= deadline) {
        throw new Error("The exam generation time budget ran out before the model finished.");
      }
      try {
        const generated = await generateText({
          model: groq.chat(plan.modelId),
          maxRetries: 0,
          temperature: 0.2,
          maxOutputTokens: plan.maxOutputTokens,
          // gpt-oss spends output tokens on hidden reasoning by default; low effort keeps room for the JSON.
          providerOptions: plan.modelId.startsWith("openai/gpt-oss")
            ? { openai: { reasoningEffort: "low" } }
            : undefined,
          prompt: plan.prompt,
        });
        return plan.parse(generated.text);
      } catch (error) {
        lastError = error;
        console.error(`${plan.label} attempt failed`, {
          modelId: plan.modelId,
          errorName: error instanceof Error ? error.name : "UnknownError",
          message: error instanceof Error ? error.message.slice(0, 300) : undefined,
          statusCode: APICallError.isInstance(error) ? error.statusCode : undefined,
          providerCode: providerErrorCode(error),
        });
        if (APICallError.isInstance(error) && (error.statusCode === 401 || error.statusCode === 403)) {
          throw error;
        }
        if (isRateLimitError(error) && !rateLimitRetried) {
          rateLimitRetried = true;
          const wait = retryDelayMs(error);
          if (wait !== undefined && Date.now() + wait < deadline) {
            await sleep(wait);
            continue;
          }
        }
        break;
      }
    }
  }
  throw lastError;
}

export async function POST(request: Request) {
  const deadline = Date.now() + TIME_BUDGET_MS;
  if (!request.headers.get("cookie")) return NextResponse.json({ detail: "Please sign in to continue." }, { status: 401 });
  const parsed = requestSchema.safeParse(await request.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ detail: "Choose one or more valid study documents." }, { status: 422 });
  if (!process.env.GROQ_API_KEY) return NextResponse.json({ detail: "Exam generation requires GROQ_API_KEY to be configured." }, { status: 503 });

  const contextResponse = await backendRequest(request, "/api/exams/context", {
    method: "POST",
    body: JSON.stringify({
      document_ids: parsed.data.documentIds,
      weak_topics: parsed.data.weakTopics,
    }),
  });
  const context = await contextResponse.json().catch(() => ({}));
  if (!contextResponse.ok) return NextResponse.json(
    { detail: context.detail || "Could not retrieve the selected study documents." },
    { status: contextResponse.status },
  );
  const parsedChunks = z.array(chunkSchema).safeParse(context.chunks);
  if (!parsedChunks.success) return NextResponse.json(
    { detail: "The study documents returned data in an unexpected format." },
    { status: 502 },
  );
  // Duplicate chunk ids would make the same passage look like two sources.
  const chunks = [...new Map(parsedChunks.data.map((chunk) => [chunk.chunk_id, chunk])).values()];
  if (!chunks.length) return NextResponse.json(
    { detail: "No retrievable study text was found in the selected documents." },
    { status: 422 },
  );

  const groq = createOpenAI({
    baseURL: "https://api.groq.com/openai/v1",
    apiKey: process.env.GROQ_API_KEY,
  });
  const modelIds = [...new Set([
    process.env.GROQ_EXAM_MODEL || process.env.GROQ_MODEL || "openai/gpt-oss-120b",
    process.env.GROQ_CHAT_MODEL || "openai/gpt-oss-20b",
  ])];
  const primaryModelId = modelIds[0];
  const fallbackModelId = modelIds[1] as string | undefined;
  const questionsPerTopic = parsed.data.questionsPerTopic;
  const weakTopics = parsed.data.weakTopics.slice(0, 8).map((topic) => topic.slice(0, 80));

  // Stage 1: identify topics. Full context first, then smaller context, then the fallback model.
  const discoveryPrompt = (sourceContext: string) => [
    "Identify every distinct major study topic clearly supported by these retrieved document chunks.",
    "Combine repeated or very narrow subtopics into their main topic. Do not invent topics or use outside knowledge.",
    "Return concise, distinct topic names and a short exam title.",
    'Return only valid JSON with this shape: {"title":"...","topics":["..."]}.',
    weakTopics.length ? `Prioritize these topics if they are supported by the chunks: ${weakTopics.join(", ")}.` : "",
    "Retrieved chunks:",
    sourceContext,
  ].filter(Boolean).join("\n\n");
  const discoveryPlan = (modelId: string, limit: number, chunkCharacters: number): GenerationPlan<z.infer<typeof topicPlanSchema>> => ({
    label: "Document topic discovery",
    modelId,
    prompt: discoveryPrompt(buildSourceContext(selectChunksAcrossDocuments(chunks, limit), chunkCharacters)),
    maxOutputTokens: 600,
    parse: (text) => {
      const validated = topicPlanSchema.safeParse(parseModelJson(text));
      if (!validated.success) throw new ModelOutputError("The topic response did not match the required format.");
      return validated.data;
    },
  });
  const discoveryPlans = [
    discoveryPlan(primaryModelId, 12, 300),
    discoveryPlan(primaryModelId, 6, 200),
    ...(fallbackModelId ? [discoveryPlan(fallbackModelId, 6, 200)] : []),
  ];
  let topicPlan: z.infer<typeof topicPlanSchema>;
  try {
    topicPlan = await generateWithRecovery(groq, discoveryPlans, deadline);
  } catch (error) {
    return generationFailure(error);
  }

  // Dedupe case- and punctuation-insensitively, keep weak topics first, and cap the count for the time limit.
  const seenTopics = new Set<string>();
  const discovered = topicPlan.topics
    .map((topic) => topic.trim())
    .filter((topic) => {
      const key = normalizeTopic(topic);
      if (!key || seenTopics.has(key)) return false;
      seenTopics.add(key);
      return true;
    });
  const weakKeys = new Set(weakTopics.map(normalizeTopic));
  const topics = [
    ...discovered.filter((topic) => weakKeys.has(normalizeTopic(topic))),
    ...discovered.filter((topic) => !weakKeys.has(normalizeTopic(topic))),
  ].slice(0, MAX_EXAM_TOPICS);
  if (!topics.length) return NextResponse.json(
    { detail: "No distinct topics could be identified in the selected document chunks." },
    { status: 422 },
  );

  // Stage 2: questions, two topics per call. Each question cites a passage retrieved for its own topic.
  const makeBatchPlan = (
    topicBatch: string[],
    modelId: string,
    chunkLimit: number,
    chunkCharacters: number,
  ): GenerationPlan<ExamQuestion[]> => {
    const sourcesByTopic = new Map<string, RetrievedChunk[]>();
    const sourceContext = topicBatch.map((topic) => {
      const sources = selectTopicChunks(chunks, topic, chunkLimit);
      sourcesByTopic.set(normalizeTopic(topic), sources);
      return buildTopicContext(topic, sources, chunkCharacters);
    }).join("\n\n=== NEXT TOPIC ===\n\n");

    return {
      label: `Question generation for ${topicBatch.join(", ")}`,
      modelId,
      maxOutputTokens: Math.min(3000, Math.max(1200, 400 + topicBatch.length * questionsPerTopic * 150)),
      prompt: [
        "Create questions only from the retrieved chunks listed under each topic.",
        `Return exactly ${questionsPerTopic} questions for each of these topics: ${topicBatch.join("; ")}.`,
        "Return each topic with its exact supplied name. Do not omit, merge, or add topics.",
        "Each question must have four distinct options, one correct answer, and a concise grounded explanation.",
        "Set sourceIndex to the 1-based SOURCE number listed under that question's topic. Never use outside knowledge.",
        'Return JSON shaped as {"questionsByTopic":[{"topic":"exact topic","questions":[{"prompt":"...","options":["...","...","...","..."],"correctIndex":0,"explanation":"...","sourceIndex":1}]}]}.',
        "Return only valid JSON. Do not include markdown fences or text outside the JSON object.",
        sourceContext,
      ].join("\n\n"),
      parse: (text) => {
        const parsedBatch = batchResponseSchema.safeParse(parseModelJson(text));
        if (!parsedBatch.success) throw new ModelOutputError("The topic questions did not match the required format.");
        const groups = parsedBatch.data.questionsByTopic;
        const byTopic = new Map(groups.map((group) => [normalizeTopic(group.topic), group.questions] as const));

        return topicBatch.flatMap((topic, index) => {
          const key = normalizeTopic(topic);
          const rawQuestions = byTopic.get(key)
            ?? (groups.length === topicBatch.length ? groups[index].questions : undefined);
          if (!rawQuestions) throw new ModelOutputError(`The model returned no questions for "${topic}".`);
          const sources = sourcesByTopic.get(key) ?? [];
          if (!sources.length) throw new ModelOutputError(`No source passages were available for "${topic}".`);

          const valid = rawQuestions.flatMap((raw) => {
            const question = questionSchema.safeParse(raw);
            return question.success ? [question.data] : [];
          });
          if (valid.length < questionsPerTopic) {
            throw new ModelOutputError(`Only ${valid.length} of ${questionsPerTopic} questions for "${topic}" were valid.`);
          }
          return valid.slice(0, questionsPerTopic).map((question): ExamQuestion => {
            // An out-of-range sourceIndex is clamped to the nearest real passage instead of failing the batch.
            const source = sources[Math.min(Math.max(question.sourceIndex, 1), sources.length) - 1];
            return {
              topic,
              prompt: question.prompt,
              options: question.options,
              correctIndex: question.correctIndex,
              explanation: question.explanation,
              source: {
                chunk_id: source.chunk_id,
                document_id: source.document_id,
                document: source.document,
                page: Math.max(0, Math.trunc(source.page ?? 0)),
                score: source.score ?? 0,
              },
            };
          });
        });
      },
    };
  };
  const batchPlans = (topicBatch: string[]) => {
    const plans = [
      makeBatchPlan(topicBatch, primaryModelId, 3, 700),
      makeBatchPlan(topicBatch, primaryModelId, 2, 400),
    ];
    if (fallbackModelId) plans.push(makeBatchPlan(topicBatch, fallbackModelId, 2, 400));
    return plans;
  };

  const topicBatches = Array.from({ length: Math.ceil(topics.length / 2) }, (_, index) =>
    topics.slice(index * 2, index * 2 + 2)
  );
  const questions: ExamQuestion[] = [];
  for (const topicBatch of topicBatches) {
    try {
      questions.push(...await generateWithRecovery(groq, batchPlans(topicBatch), deadline));
    } catch (error) {
      return generationFailure(error);
    }
  }

  const generatedExam = { title: topicPlan.title.trim().slice(0, 160) || "Study exam", questions };
  const validatedExam = examSchema.safeParse(generatedExam);
  if (!validatedExam.success) {
    console.error(
      "Generated exam failed application validation",
      validatedExam.error.issues.map(({ path, message }) => ({ path, message })),
    );
    return NextResponse.json(
      { detail: "The generated topic questions did not pass validation. Please try again." },
      { status: 502 },
    );
  }

  const examId = crypto.randomUUID();
  let savedResponse: Response;
  try {
    savedResponse = await backendRequest(request, "/api/exams", {
      method: "POST",
      body: JSON.stringify({
        id: examId,
        title: validatedExam.data.title,
        document_ids: parsed.data.documentIds,
        questions: validatedExam.data.questions,
      }),
    });
  } catch (error) {
    console.error("Could not save generated exam", error);
    return NextResponse.json(
      { detail: "The exam was generated, but could not be saved. Please try again." },
      { status: 502 },
    );
  }
  const saved = await savedResponse.json().catch(() => ({}));
  if (!savedResponse.ok) return NextResponse.json(
    { detail: saved.detail || "Could not save this exam." },
    { status: savedResponse.status },
  );
  return NextResponse.json({
    id: examId,
    title: validatedExam.data.title,
    documentIds: parsed.data.documentIds,
    questions: validatedExam.data.questions,
  });
}