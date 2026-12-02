"use client";

import type { TopicMastery } from "./types";

type Props={
  topics:TopicMastery[];
  loading?:boolean;
  onStartReview:()=>void;
};

export function KnowledgeMap({topics,loading=false,onStartReview}:Props) {
  const weak=topics.filter(topic=>topic.level!=="Strong");
  return <aside className="knowledge-map" aria-label="Live knowledge map">
    <div className="knowledge-map-heading"><div><span className="nav-label">Exam insights</span><h2>Knowledge map</h2></div><span className="knowledge-map-count">{topics.length}</span></div>
    <p className="knowledge-map-description">Confidence and correctness together indicate mastery.</p>
    <div className="knowledge-map-topics">
      {loading&&<p className="knowledge-map-empty">Updating topic mastery…</p>}
      {!loading&&!topics.length&&<p className="knowledge-map-empty">Answer exam questions to build your topic map.</p>}
      {topics.map(topic=><div className={`mastery-topic ${topic.level.toLowerCase()} ${topic.flagged?"flagged":""}`} key={topic.topic}>
        <div className="mastery-topic-label"><strong>{topic.topic}</strong><span>{topic.flagged?"Confident miss":topic.level}</span></div>
        <div className="mastery-track" role="progressbar" aria-label={`${topic.topic} mastery`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(topic.score*100)}>
          <span style={{width:`${Math.round(topic.score*100)}%`}}/>
        </div>
        <small>{topic.attempts?`${topic.attempts} answer${topic.attempts===1?"":"s"} · ${Math.round(topic.score*100)}% mastery`:"Added from chat · revisit this topic"}</small>
      </div>)}
    </div>
    {weak.length>0&&<button type="button" className="review-weak-button" onClick={onStartReview}>Review weak topics <span>→</span></button>}
  </aside>;
}
