"use client";

import type { KnowledgeGap, TopicMastery } from "./types";

type Props={
  topics:TopicMastery[];
  gaps:KnowledgeGap[];
  loading?:boolean;
  examResult?:{title:string;correct:number;total:number}|null;
  onStartFocusedExam:(topics:string[])=>void;
  onOpenQuestion?:(question:string)=>void;
};

export function GapReport({
  topics,gaps,loading=false,examResult,onStartFocusedExam,onOpenQuestion,
}:Props) {
  const weak=topics.filter(topic=>topic.level!=="Strong");
  return <section className="gap-report">
    <header className="gap-report-heading">
      <div><span className="nav-label">{examResult?"EXAM COMPLETE":"LEARNING HISTORY"}</span><h2>{examResult?"Your results and gap report":"Knowledge gaps"}</h2><p>{examResult?`You answered ${examResult.correct} of ${examResult.total} questions correctly in ${examResult.title}.`:"Topics saved from chats and assessed in your document-based exams."}</p></div>
      {weak.length>0&&<button type="button" className="new-chat gap-start-button" onClick={()=>onStartFocusedExam(weak.map(topic=>topic.topic))}>Retest weak topics <span>→</span></button>}
    </header>
    {examResult&&<div className="exam-result-summary"><strong>{examResult.total?Math.round(examResult.correct/examResult.total*100):0}%</strong><span>correct answers</span><div className="mastery-track"><span style={{width:`${examResult.total?examResult.correct/examResult.total*100:0}%`}}/></div></div>}
    {loading?<p className="gap-report-empty">Loading your topic history…</p>:<>
      <div className="gap-report-section"><div className="section-heading"><div><h3>Topic mastery history</h3><p>Correct answers count more when you are confident; confident mistakes are flagged.</p></div></div>
        {topics.length?<div className="gap-topic-grid">{topics.map(topic=><article className={`gap-topic-card ${topic.level.toLowerCase()} ${topic.flagged?"flagged":""}`} key={topic.topic}>
          <div className="gap-topic-top"><strong>{topic.topic}</strong><span>{topic.flagged?"Confident miss":topic.level}</span></div>
          <div className="mastery-track"><span style={{width:`${Math.round(topic.score*100)}%`}}/></div>
          <small>{topic.attempts?`${topic.attempts} exam answer${topic.attempts===1?"":"s"} · ${Math.round(topic.score*100)}% weighted mastery`:"Added from a chat and not yet tested"}</small>
          {!!topic.history?.length&&<div className="mastery-history" aria-label="Recent answer history">{topic.history.map((attempt,index)=><span
            key={`${attempt.exam_id||topic.topic}-${attempt.answered_at||index}`}
            className={attempt.correct?"correct":"incorrect"}
            title={`${attempt.correct?"Correct":"Incorrect"} · ${attempt.confidence} confidence`}
            aria-label={`${attempt.correct?"Correct":"Incorrect"}, ${attempt.confidence} confidence`}
          />)}</div>}
        </article>)}</div>:<p className="gap-report-empty">Your mastery history will appear after you save a chat question or complete an exam.</p>}
      </div>
      <div className="gap-report-section"><div className="section-heading"><div><h3>Saved questions</h3><p>Questions you marked with “Add to my gaps” in a chat.</p></div></div>
        {gaps.length?<div className="saved-gap-list">{gaps.map(gap=><article className="saved-gap-card" key={gap.id}>
          <span className="gap-card-topic">{gap.topic}</span><h4>{gap.question}</h4><p>{gap.answer.slice(0,320)}{gap.answer.length>320?"…":""}</p>
          {gap.sources.length>0&&<small>Grounded in {gap.sources.map(source=>`${source.document}, page ${source.page}`).join(" · ")}</small>}
          {onOpenQuestion&&<button type="button" className="gap-ask-button" onClick={()=>onOpenQuestion(gap.question)}>Ask about this in chat</button>}
        </article>)}</div>:<p className="gap-report-empty">No saved questions yet. Use “Add to my gaps” below a grounded answer.</p>}
      </div>
      {examResult&&weak.length>0&&<div className="revision-plan"><div><span className="nav-label">NEXT STUDY SESSION</span><h3>Your revision plan</h3></div><ol>{weak.slice(0,4).map((topic,index)=><li key={topic.topic}><span>{index+1}</span><div><strong>Review {topic.topic}</strong><small>{topic.flagged?"Recheck the concept behind your confident incorrect answer.":topic.attempts?`Practice this topic again to strengthen ${Math.round(topic.score*100)}% weighted mastery.`:"Start with the saved question and test yourself."}</small></div></li>)}</ol></div>}
    </>}
  </section>;
}
