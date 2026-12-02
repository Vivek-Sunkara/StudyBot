"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { DefaultChatTransport } from "ai";
import { useChat } from "@ai-sdk/react";
import { Composer } from "./Composer";
import { QuestionList } from "./QuestionList";
import type { IconName, MessageMedia, Source, StudyMessage, UploadResult } from "./types";

type Props = {
  conversationId:string;
  initialMessages:StudyMessage[];
  language:"auto"|"English"|"Telugu"|"Hindi"|"Tamil";
  statusMessage:string;
  uploading:boolean;
  onUpload:(file:File)=>Promise<UploadResult|null>;
  onStatus:(message:string)=>void;
  onChatsChanged:()=>Promise<void>;
  onUploadPicker:(kind:"document"|"image"|"video")=>void;
  onPrompt:(prompt:string)=>void;
  prompt:string;
  onPromptConsumed:()=>void;
  onAddGap:(question:string,answer:string,sources:Source[])=>void;
  renderIcon:(name:IconName)=>React.ReactNode;
  hidden:boolean;
};

function messageText(message:StudyMessage) {
  return message.parts.filter(part=>part.type==="text").map(part=>part.text).join("\n").trim();
}

function isAttachmentMessage(message:StudyMessage) {
  return Boolean(message.metadata?.isAttachment)||messageText(message).startsWith("Attached ");
}

function sourceList(metadata:StudyMessage["metadata"]):Source[] {
  return Array.isArray(metadata?.sources)?metadata.sources:[];
}

export function ChatView({
  conversationId,initialMessages,language,statusMessage,uploading,onUpload,onStatus,onChatsChanged,
  onUploadPicker,onPrompt,onAddGap,prompt,onPromptConsumed,renderIcon,hidden,
}:Props) {
  const transport=useMemo(()=>new DefaultChatTransport<StudyMessage>({
    api:"/api/chat/stream",
    credentials:"include",
    body:{conversationId,language},
    prepareSendMessagesRequest:({body,messages})=>({
      body:{...(body||{}),messages:messages.slice(-40)},
    }),
  }),[conversationId,language]);
  const {messages,status,sendMessage,setMessages}=useChat<StudyMessage>({
    id:conversationId,
    messages:initialMessages,
    transport,
    onError:error=>onStatus(error.message||"Could not generate a grounded answer."),
    onFinish:()=>{onStatus("Grounded response ready");void onChatsChanged();},
  });
  const conversationRef=useRef<HTMLDivElement>(null);
  const [mobileQuestionsOpen,setMobileQuestionsOpen]=useState(false);
  const previousLanguage=useRef<"auto"|"English"|"Telugu"|"Hindi"|"Tamil">("auto");
  const busy=status!=="ready"||uploading;

  useEffect(()=>{
    if(status!=="ready")return;
    if(previousLanguage.current===language)return;
    previousLanguage.current=language;
    if(language==="auto"){
      setMessages(current=>current.map(message=>message.metadata?.originalContent
        ?{...message,parts:[{type:"text",text:message.metadata.originalContent}]}
        :message));
      onStatus("Original conversation restored");
      return;
    }
    const snapshot=messages;
    void Promise.all(snapshot.map(async message=>{
      const source=message.metadata?.originalContent||messageText(message);
      if(!source)return message;
      const response=await fetch("/api/translate",{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({text:source,language}),
      });
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(data.detail||"Translation failed");
      return {
        ...message,
        parts:[{type:"text" as const,text:String(data.text)}],
        metadata:{...message.metadata,originalContent:source},
      };
    })).then(translated=>setMessages(translated)).then(()=>{
      onStatus(`Conversation translated to ${language}`);
    }).catch(error=>{
      onStatus(error instanceof Error?error.message:"Translation failed");
    });
  },[language,status]);

  useEffect(()=>{
    const conversation=conversationRef.current;
    if(conversation)conversation.scrollTop=conversation.scrollHeight;
  },[messages,status]);

  async function submit(text:string) {
    onStatus("Retrieving your study material...");
    await sendMessage({text});
  }

  async function attach(file:File) {
    onStatus(`Indexing ${file.name} in this chat...`);
    const result=await onUpload(file);
    if(!result)return null;
    const userMessage=`Attached ${file.name}`;
    const response=await fetch(`/api/chats/${encodeURIComponent(conversationId)}/messages`,{
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({user_message:userMessage,assistant_message:result.content,sources:[]}),
    });
    const data=await response.json().catch(()=>({}));
    if(!response.ok)throw new Error(data.detail||"Could not save this attachment in the chat.");
    setMessages(current=>[
      ...current,
      {id:crypto.randomUUID(),role:"user",parts:[{type:"text",text:userMessage}],metadata:{media:[result.media],isAttachment:true}},
      {id:crypto.randomUUID(),role:"assistant",parts:[{type:"text",text:result.content}],metadata:{originalContent:result.content,media:[result.media]}},
    ]);
    await onChatsChanged();
    return result;
  }

  function sourceMarkerText(text:string,messageId:string) {
    return text.replace(/\[SOURCE\s+(\d+)\]/gi,(_marker,number:string)=>`[${number}](#source-${messageId}-${number})`);
  }

  async function runAnswerAction(kind:"quiz"|"simpler",answer:string) {
    const prompt=kind==="quiz"
      ?`Quiz me with one question based only on this answer and its cited sources: ${answer.slice(0,1000)}`
      :`Explain this answer more simply, using only the cited sources: ${answer.slice(0,1000)}`;
    await submit(prompt);
  }

  return <section className={`chat-workspace-layout ${hidden?"dashboard-hidden":""}`}>
    <div className="chat-main">
      <button
        type="button"
        className="mobile-question-toggle"
        aria-controls="chat-question-list"
        aria-expanded={mobileQuestionsOpen}
        onClick={()=>setMobileQuestionsOpen(open=>!open)}
      >Questions in this chat <span>{messages.filter(message=>message.role==="user"&&!isAttachmentMessage(message)).length}</span></button>
      <div className="conversation chat" ref={conversationRef} aria-live="polite">
        {!messages.length&&<section className="welcome">
          <div className="welcome-mark"><div className="welcome-orb">{renderIcon("sparkle")}</div></div>
          <h1>Let&apos;s study something new.</h1><p>Learn Smarter with Your AI Study Assistant</p>
          <div className="action-grid">
            <button className="action-card cyan" onClick={()=>document.querySelector<HTMLTextAreaElement>(".chat-composer textarea")?.focus()}><span className="action-icon">{renderIcon("chat")}</span><strong>Chat with your sources</strong><b>→</b></button>
            <button className="action-card blue" onClick={()=>onUploadPicker("document")}><span className="action-icon">{renderIcon("document")}</span><strong>Upload a document</strong><b>→</b></button>
            <button className="action-card violet" onClick={()=>onUploadPicker("image")}><span className="action-icon">{renderIcon("image")}</span><strong>Analyze an image</strong><b>→</b></button>
            <button className="action-card lavender" onClick={()=>onUploadPicker("video")}><span className="action-icon">{renderIcon("video")}</span><strong>Analyze a video</strong><b>→</b></button>
            <button className="action-card gold" onClick={()=>onPrompt("Calculate ")}><span className="action-icon">{renderIcon("calculator")}</span><strong>Use calculator</strong><b>→</b></button>
            <button className="action-card pink" onClick={()=>onPrompt("Summarize the uploaded material")}><span className="action-icon">{renderIcon("list")}</span><strong>Summarize</strong><b>→</b></button>
          </div>
        </section>}
        {messages.map((message,index)=>{
          const text=messageText(message);
          const sources=sourceList(message.metadata);
          const media=(message.metadata?.media||[]) as MessageMedia[];
          const questionId=message.role==="user"?`question-${message.id}`:undefined;
          return <article
            className={`message ${message.role}`}
            key={message.id}
            id={questionId}
            data-message-index={index}
          >
            <div className="message-head"><div className="message-avatar">{message.role==="assistant"?"S":"Y"}</div><div><b>{message.role==="assistant"?"StudyRAG":"You"}</b><time>{message.role==="assistant"?"Study session":"Question"}</time></div></div>
            {media.length>0&&<div className="message-media">{media.map((item,itemIndex)=>item.type==="document"
              ?<div className="media-item document-preview" key={`${item.name}-${itemIndex}`}><div className="doc-icon">{renderIcon("document")}</div><div className="doc-info"><strong>{item.name}</strong><small>Document indexed</small></div></div>
              :item.type==="image"
                ?<div className="media-item image-preview" key={`${item.name}-${itemIndex}`}><img src={item.url} alt={item.name}/><div className="media-label">{item.name}</div></div>
                :<div className="media-item video-preview" key={`${item.name}-${itemIndex}`}><div className="video-placeholder">{renderIcon("play")}</div><div className="media-label">{item.name}</div></div>
            )}</div>}
            <div className="message-copy">
              {message.role==="assistant"
                ?<ReactMarkdown remarkPlugins={[remarkGfm]} components={{
                  a:({href,children})=>href?.startsWith("#source-")
                    ?<a className="citation-chip" href={href} aria-label={`Jump to source ${String(children)}`}>{children}</a>
                    :<a href={href} target="_blank" rel="noreferrer">{children}</a>,
                }}>{sourceMarkerText(text,message.id)}</ReactMarkdown>
                :text}
            </div>
            {message.role==="assistant"&&sources.length>0&&<div className="sources">
              <div className="sources-heading">Grounded in</div>
              {sources.map((source,sourceIndex)=><div className="source-item" id={`source-${message.id}-${sourceIndex+1}`} key={`${source.chunk_id}-${sourceIndex}`}>
                <span className="source-file">{renderIcon("document")}</span><div><strong>{source.document}</strong><small>Page {source.page} · relevance {Number(source.score).toFixed(2)}</small></div>
              </div>)}
            </div>}
            {message.role==="assistant"&&sources.length>0&&<div className="answer-actions">
              <button type="button" onClick={()=>void runAnswerAction("quiz",text)}>Quiz me on this</button>
              <button type="button" onClick={()=>void runAnswerAction("simpler",text)}>Explain simpler</button>
              <button type="button" onClick={()=>onAddGap(
                messageText([...messages.slice(0,index)].reverse().find(item=>item.role==="user"&&!isAttachmentMessage(item))||message),
                text,
                sources,
              )}>Add to my gaps</button>
            </div>}
          </article>;
        })}
        {busy&&<div className="typing" role="status"><span></span><span></span><span></span><em>{uploading?"Indexing your attachment...":status==="ready"?"Thinking with your sources...":status}</em></div>}
      </div>
      {!busy&&statusMessage&&statusMessage!=="Ready to explore"&&<div className="chat-status" role="status">{statusMessage}</div>}
      <Composer
        busy={status!=="ready"}
        uploading={uploading}
        onSend={submit}
        onUpload={attach}
        onStatus={onStatus}
        renderIcon={renderIcon}
        prompt={prompt}
        onPromptConsumed={onPromptConsumed}
      />
    </div>
    <QuestionList messages={messages} mobileOpen={mobileQuestionsOpen} onQuestionSelect={()=>setMobileQuestionsOpen(false)}/>
  </section>;
}
