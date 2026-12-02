"use client";

import { useEffect, useRef, useState } from "react";
import type { IconName, UploadResult } from "./types";

type Props = {
  busy:boolean;
  uploading:boolean;
  onSend:(text:string)=>Promise<void>;
  onUpload:(file:File)=>Promise<UploadResult|null>;
  onStatus:(message:string)=>void;
  renderIcon:(name:IconName)=>React.ReactNode;
  prompt?:string;
  onPromptConsumed?:()=>void;
};

export function Composer({busy,uploading,onSend,onUpload,onStatus,renderIcon,prompt,onPromptConsumed}:Props) {
  const [input,setInput]=useState("");
  const fileInput=useRef<HTMLInputElement>(null);

  useEffect(()=>{
    if(!prompt)return;
    setInput(current=>current?current:prompt);
    onPromptConsumed?.();
  },[prompt,onPromptConsumed]);

  async function submit(event:React.FormEvent) {
    event.preventDefault();
    const text=input.trim();
    if(!text||busy||uploading)return;
    setInput("");
    await onSend(text);
  }

  async function selectFile(file:File) {
    try {
      const result=await onUpload(file);
      if(result)onStatus(result.indexed?`${file.name} indexed in this chat`:`${file.name} attached; its contents are not searchable yet`);
    } catch(error) {
      onStatus(error instanceof Error?error.message:"Could not attach the file.");
    }
  }

  return <form onSubmit={submit} className="composer chat-composer">
    <div className="composer-shell">
      <button
        type="button"
        className="icon-button composer-attach"
        aria-label="Attach and index a file in this chat"
        title="Attach and index a file in this chat"
        onClick={()=>fileInput.current?.click()}
        disabled={busy||uploading}
      >{renderIcon("attach")}</button>
      <textarea
        value={input}
        onChange={event=>setInput(event.target.value)}
        rows={1}
        placeholder="Ask anything about your material, or attach a file…"
        aria-label="Ask about your study material"
        disabled={busy||uploading}
      />
      <button className="send-button" disabled={busy||uploading||!input.trim()} aria-label="Send message">
        {busy?<span className="send-spinner"/>:renderIcon("send")}
      </button>
    </div>
    <small className="composer-hint">Attachments join this chat; supported document text is indexed for retrieval.</small>
    <input
      ref={fileInput}
      hidden
      type="file"
      accept=".pdf,.docx,.txt,.md,.csv,image/*,video/*"
      onChange={event=>{
        const file=event.target.files?.[0];
        event.target.value="";
        if(file)void selectFile(file);
      }}
    />
  </form>;
}
