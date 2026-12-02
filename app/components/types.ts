import type { UIMessage } from "ai";

export type IconName = "chat"|"document"|"image"|"video"|"calculator"|"settings"|"attach"|"send"|"play"|"list"|"sparkle"|"exam"|"gaps"|"library"|"chevron";
export type Source = {
  chunk_id:string;
  document_id:string;
  document:string;
  page:number;
  score:number;
};
export type MessageMedia = {type:string;url:string;name:string};
export type StudyMetadata = {
  sources?:Source[];
  originalContent?:string;
  media?:MessageMedia[];
  isAttachment?:boolean;
};
export type StudyMessage = UIMessage<StudyMetadata>;
export type KnowledgeDocument = {
  id:number|string;
  filename:string;
  file_type:string;
  kind:string;
  chunks:number;
  created_at?:string;
};
export type Conversation = {id:string;title:string;message_count:number;updated_at:string};
export type UploadResult = {
  content:string;
  media:MessageMedia;
  indexed:boolean;
};
export type TopicMastery = {
  topic:string;
  score:number;
  attempts:number;
  confident_wrong:number;
  flagged:boolean;
  level:"Strong"|"Review"|"Gap";
  last_seen:string|null;
  history?:Array<{exam_id?:string;correct:boolean;confidence:"guess"|"unsure"|"sure";answered_at:string|null}>;
};
export type KnowledgeGap = {
  id:string;
  topic:string;
  question:string;
  answer:string;
  sources:Source[];
  created_at:string;
};
export type ExamQuestion = {
  topic:string;
  prompt:string;
  options:string[];
  correctIndex:number;
  explanation:string;
  source:Source;
};
export type Exam = {
  id:string;
  title:string;
  documentIds:string[];
  questions:ExamQuestion[];
};
