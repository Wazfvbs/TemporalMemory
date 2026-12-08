"""Persist a deferred proposal and its resolution in the fact database."""

from contextlib import closing

from temporal_memory_next.memory.clarifications import Clarification, ClarificationConflict


class ClarificationStorage:
    def save_clarification(self, item: Clarification):
        proposal = item.deferred.proposal
        with self._transaction() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS clarifications (
                session_id TEXT NOT NULL, proposal_id TEXT NOT NULL,
                source_id TEXT NOT NULL REFERENCES sources(source_id), record_json TEXT NOT NULL,
                PRIMARY KEY(session_id, proposal_id))""")
            source = conn.execute("SELECT text FROM sources WHERE session_id=? AND source_id=?",
                                  (proposal.session_id, proposal.source_id)).fetchone()
            quote = proposal.evidence
            if (source is None or proposal.raw_text != source["text"] or
                    quote.end > len(proposal.raw_text) or proposal.raw_text[quote.start:quote.end] != quote.text):
                raise ValueError("clarification_source_mismatch")
            existing = self._load_clarification(conn, proposal.session_id, proposal.proposal_id)
            if existing is None:
                conn.execute("INSERT INTO clarifications VALUES(?,?,?,?)", (
                    proposal.session_id, proposal.proposal_id, proposal.source_id, item.model_dump_json()))
            elif existing.deferred.proposal != proposal:
                raise ValueError("clarification_proposal_identity_conflict")

    @staticmethod
    def _has_clarifications(conn):
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clarifications'").fetchone()

    @staticmethod
    def _load_clarification(conn, session_id, proposal_id):
        row = conn.execute("SELECT record_json FROM clarifications WHERE session_id=? AND proposal_id=?",
                           (session_id, proposal_id)).fetchone()
        return Clarification.model_validate_json(row[0]) if row else None

    def clarifications(self, session_id):
        with closing(self._connect()) as conn:
            if not self._has_clarifications(conn):
                return ()
            rows = conn.execute("SELECT record_json FROM clarifications WHERE session_id=? ORDER BY rowid",
                                (session_id,))
            return tuple(Clarification.model_validate_json(row[0]) for row in rows)

    def clarification(self, session_id, proposal_id):
        with closing(self._connect()) as conn:
            item = (self._load_clarification(conn, session_id, proposal_id)
                    if self._has_clarifications(conn) else None)
            if item is None:
                raise KeyError("clarification_not_found")
            return item

    def finish_clarification(self, session_id, proposal_id, resolution, decision, source, run_id, timestamp):
        with self._transaction() as conn:
            item = self._load_clarification(conn, session_id, proposal_id)
            if item is None:
                raise KeyError("clarification_not_found")
            if item.status != "pending":
                raise ClarificationConflict("clarification_already_resolved")
            versions = ()
            if resolution.action == "confirm":
                head = conn.execute("SELECT v.version_id FROM versions v JOIN memories m ON m.memory_id=v.memory_id "
                                    "WHERE m.session_id=? AND m.memory_id=? ORDER BY v.revision DESC LIMIT 1",
                                    (session_id, resolution.target_memory_id)).fetchone()
                if head is None or head[0] != resolution.expected_version_id:
                    raise ClarificationConflict("clarification_target_changed")
                conn.execute("INSERT INTO sources VALUES(?,?,?,?,?)",
                             (source.source_id, session_id, source.text,
                              source.message_at.isoformat(), source.known_at.isoformat()))
                if decision.change_set is not None:
                    committed = self._commit_with_connection(conn, decision.change_set)
                    versions = committed.version_ids
            result = item.model_copy(update={
                "status": "confirmed" if resolution.action == "confirm" else "ignored",
                "resolution": resolution, "resolved_at": timestamp, "resolution_run_id": run_id,
                "resolution_source_id": source.source_id if source else None, "committed_version_ids": versions,
            })
            conn.execute("UPDATE clarifications SET record_json=? WHERE session_id=? AND proposal_id=?",
                         (result.model_dump_json(), session_id, proposal_id))
            return result
