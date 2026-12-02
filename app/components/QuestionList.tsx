"use client";

import { useEffect, useMemo, useState } from "react";
import type { StudyMessage } from "./types";

function messageText(message:StudyMessage|undefined) {
  return message?.parts
    .filter(part=>part.type==="text")
    .map(part=>part.text)
    .join("\n")
    .trim()||"";
}

function isAttachmentMessage(message:StudyMessage) {
  return Boolean(message.metadata?.isAttachment)||messageText(message).startsWith("Attached ");
}

export function QuestionList({messages,mobileOpen=false,onQuestionSelect}:{messages:StudyMessage[];mobileOpen?:boolean;onQuestionSelect?:()=>void}) {
  const [expandedId,setExpandedId]=useState<string|null>(null);
  const [activeId,setActiveId]=useState<string|null>(null);
  const questions=useMemo(()=>messages.reduce<Array<{message:StudyMessage;answer:string}>>((items,message,index)=>{
    if(message.role==="user"&&!isAttachmentMessage(message)){
      const answer=messages.slice(index+1).find(item=>item.role==="assistant");
      items.push({message,answer:messageText(answer)});
    }
    return items;
  },[]),[messages]);

  useEffect(()=>{
    const root=document.querySelector(".conversation");
    const targets=questions.map(question=>document.getElementById(`question-${question.message.id}`))
      .filter((element):element is HTMLElement=>element instanceof HTMLElement);
    if(!root||!targets.length)return;
    const observer=new IntersectionObserver(entries=>{
      const visible=entries
        .filter(entry=>entry.isIntersecting)
        .sort((left,right)=>left.boundingClientRect.top-right.boundingClientRect.top)[0];
      if(visible)setActiveId(visible.target.id.replace("question-",""));
    },{root,rootMargin:"-15% 0px -70% 0px",threshold:0});
    targets.forEach(target=>observer.observe(target));
    return ()=>observer.disconnect();
  },[questions]);

  function jumpTo(id:string) {
    setActiveId(id);
    document.getElementById(`question-${id}`)?.scrollIntoView({behavior:"smooth",block:"center"});
  }

  return <aside className={`question-list-panel ${mobileOpen?"mobile-open":""}`} id="chat-question-list" aria-label="Questions in this chat">
    <div className="question-list-heading"><span className="nav-label">Questions in this chat</span><strong>{questions.length}</strong></div>
    <p className="question-list-help">Click a question to jump to it. Use the arrow to see its summary.</p>
    <div className="question-list-items">
      {questions.map(({message,answer},index)=>{
        const id=message.id;
        const expanded=expandedId===id;
        const active=activeId===id;
        return <article className={`question-list-item ${active?"active":""} ${expanded?"expanded":""}`} key={id}>
          <div className="question-row">
            <span className="question-number">{index+1}</span>
            <button type="button" className="question-jump" onClick={()=>{jumpTo(id);onQuestionSelect?.();}} aria-label={`Jump to question ${index+1}: ${messageText(message)}`}>
              {messageText(message)}
            </button>
            <button
              type="button"
              className="question-expand"
              aria-label={`${expanded?"Hide":"Show"} answer summary for question ${index+1}`}
              aria-expanded={expanded}
              onClick={()=>setExpandedId(current=>current===id?null:id)}
            >⌄</button>
          </div>
          {expanded&&<div className="question-summary"><span>Summary</span><p>{answer?`${answer.slice(0,190)}${answer.length>190?"…":""}`:"Answer is being generated."}</p></div>}
        </article>;
      })}
      {!questions.length&&<p className="question-list-empty">Your questions will appear here as you study.</p>}
    </div>
    {activeId&&<div className="question-list-status" aria-live="polite">
      Now viewing question {Math.max(1,questions.findIndex(item=>item.message.id===activeId)+1)}
    </div>}
  </aside>;
}
