"use client";

import { useRef, useState } from "react";
import type { Conversation, IconName, KnowledgeDocument } from "./types";

type Props={
  documents:KnowledgeDocument[];
  chats:Conversation[];
  onNewChat:()=>void;
  onUpload:(kind:"document"|"image"|"video",file:File)=>void;
  onOpenChat:(id:string)=>void;
  onRenameDocument:(item:KnowledgeDocument,name:string)=>Promise<void>;
  onRenameChat:(item:Conversation,name:string)=>Promise<void>;
  onDeleteDocument:(item:KnowledgeDocument)=>void;
  onDeleteChat:(item:Conversation)=>void;
  renderIcon:(name:IconName)=>React.ReactNode;
};

export function LibraryView({
  documents,chats,onNewChat,onUpload,onOpenChat,onRenameDocument,onRenameChat,
  onDeleteDocument,onDeleteChat,renderIcon,
}:Props) {
  const [editingKey,setEditingKey]=useState<string|null>(null);
  const [editingName,setEditingName]=useState("");
  const docsInput=useRef<HTMLInputElement>(null);
  const imageInput=useRef<HTMLInputElement>(null);
  const videoInput=useRef<HTMLInputElement>(null);
  const groups=["document","image","video"] as const;

  function startRename(key:string,name:string) {
    setEditingKey(key);
    setEditingName(name);
  }
  async function saveDocument(item:KnowledgeDocument) {
    await onRenameDocument(item,editingName);
    setEditingKey(null);
  }
  async function saveChat(item:Conversation) {
    await onRenameChat(item,editingName);
    setEditingKey(null);
  }

  return <section className="dashboard-panel">
    <div className="dashboard-heading"><div><span className="nav-label">Workspace</span><h1>Study library</h1><p>Manage your study materials and return to any conversation.</p></div><button className="new-chat" onClick={onNewChat}>＋ New chat</button></div>
    <div className="dashboard-grid">
      <section className="dashboard-section">
        <div className="section-heading"><div><h2>Library</h2><p>{documents.length} uploaded items</p></div><div className="library-add">
          <button className="icon-button" onClick={()=>docsInput.current?.click()} title="Add document" aria-label="Add document">{renderIcon("document")}</button>
          <button className="icon-button" onClick={()=>imageInput.current?.click()} title="Add image" aria-label="Add image">{renderIcon("image")}</button>
          <button className="icon-button" onClick={()=>videoInput.current?.click()} title="Add video" aria-label="Add video">{renderIcon("video")}</button>
        </div></div>
        <div className="library-list">{groups.map(kind=><div className="library-group" key={kind}>
          <h3>{renderIcon(kind)}{kind}s</h3>
          {documents.filter(item=>item.kind===kind).map(item=>{
            const key=`library:${item.id}`;
            return <div className="library-item" key={String(item.id)}>
              <span className="library-item-icon">{renderIcon(kind)}</span>
              <div>{editingKey===key
                ?<input className="rename-input" aria-label={`New name for ${item.filename}`} value={editingName} onChange={event=>setEditingName(event.target.value)} onKeyDown={event=>{if(event.key==="Enter")void saveDocument(item);if(event.key==="Escape")setEditingKey(null)}} autoFocus/>
                :<><strong>{item.filename}</strong><small>{kind==="document"?`${item.chunks} chunks`:"Uploaded media"}</small></>}
              </div>
              {editingKey===key
                ?<><button className="icon-button" onClick={()=>void saveDocument(item)} title="Save name" aria-label="Save name">✓</button><button className="icon-button" onClick={()=>setEditingKey(null)} title="Cancel" aria-label="Cancel rename">×</button></>
                :<><button className="icon-button" onClick={()=>startRename(key,item.filename)} title="Rename" aria-label={`Rename ${item.filename}`}>✎</button><button className="icon-button danger" onClick={()=>onDeleteDocument(item)} title="Delete" aria-label={`Delete ${item.filename}`}>×</button></>}
            </div>;
          })}
          {!documents.some(item=>item.kind===kind)&&<p className="empty-state">No {kind}s uploaded yet.</p>}
        </div>)}</div>
      </section>
      <section className="dashboard-section">
        <div className="section-heading"><div><h2>Previous chats</h2><p>Open or rename a study session</p></div></div>
        <div className="chat-history-list">{chats.map(chat=>{
          const key=`chat:${chat.id}`;
          return <div className="library-item" key={chat.id}>
            <span className="library-item-icon">{renderIcon("chat")}</span>
            <div>{editingKey===key
              ?<input className="rename-input" aria-label={`New name for ${chat.title}`} value={editingName} onChange={event=>setEditingName(event.target.value)} onKeyDown={event=>{if(event.key==="Enter")void saveChat(chat);if(event.key==="Escape")setEditingKey(null)}} autoFocus/>
              :<><strong>{chat.title}</strong><small>{chat.message_count} messages</small></>}
            </div>
            {editingKey===key
              ?<><button className="icon-button" onClick={()=>void saveChat(chat)} title="Save name" aria-label="Save name">✓</button><button className="icon-button" onClick={()=>setEditingKey(null)} title="Cancel" aria-label="Cancel rename">×</button></>
              :<><button className="icon-button" onClick={()=>onOpenChat(chat.id)} title="Open chat" aria-label={`Open ${chat.title}`}>{renderIcon("chat")}</button><button className="icon-button" onClick={()=>startRename(key,chat.title)} title="Rename" aria-label={`Rename ${chat.title}`}>✎</button><button className="icon-button danger" onClick={()=>onDeleteChat(chat)} title="Delete chat" aria-label={`Delete ${chat.title}`}>×</button></>}
          </div>;
        })}
        {!chats.length&&<p className="empty-state">No previous chats yet.</p>}</div>
      </section>
    </div>
    <input ref={docsInput} hidden type="file" accept=".pdf,.docx,.txt,.md,.csv" onChange={event=>{const file=event.target.files?.[0];event.target.value="";if(file)onUpload("document",file);}}/>
    <input ref={imageInput} hidden type="file" accept="image/*" onChange={event=>{const file=event.target.files?.[0];event.target.value="";if(file)onUpload("image",file);}}/>
    <input ref={videoInput} hidden type="file" accept="video/*" onChange={event=>{const file=event.target.files?.[0];event.target.value="";if(file)onUpload("video",file);}}/>
  </section>;
}
