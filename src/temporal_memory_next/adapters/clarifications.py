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
                status TEXT NOT NULL DEFAULT 'pending',
                PRIMARY KEY(session_id, proposal_id))""")
            has_status = "status" in self._clarification_columns(conn)
            if has_status:
                conn.execute("CREATE INDEX IF NOT EXISTS idx_clarifications_session_status "
                             "ON clarifications(session_id, status)")
            source = conn.execute("SELECT text FROM sources WHERE session_id=? AND source_id=?",
                                  (proposal.session_id, proposal.source_id)).fetchone()
            quote = proposal.evidence
            if (source is None or proposal.raw_text != source["text"] or
                    quote.end > len(proposal.raw_text) or proposal.raw_text[quote.start:quote.end] != quote.text):
                raise ValueError("clarification_source_mismatch")
            existing = self._load_clarification(conn, proposal.session_id, proposal.proposal_id)
            if existing is None:
                values = (proposal.session_id, proposal.proposal_id, proposal.source_id, item.model_dump_json())
                if has_status:
                    conn.execute("INSERT INTO clarifications(session_id,proposal_id,source_id,record_json,status) "
                                 "VALUES(?,?,?,?,?)", (*values, item.status))
                else:
                    conn.execute("INSERT INTO clarifications(session_id,proposal_id,source_id,record_json) "
                                 "VALUES(?,?,?,?)", values)
            elif existing.deferred.proposal != proposal:
                raise ValueError("clarification_proposal_identity_conflict")

    @staticmethod
    def _clarification_columns(conn):
        return {row["name"] for row in conn.execute("PRAGMA table_info(clarifications)")}

    @staticmethod
    def _load_clarification(conn, session_id, proposal_id):
        row = conn.execute("SELECT record_json FROM clarifications WHERE session_id=? AND proposal_id=?",
                           (session_id, proposal_id)).fetchone()
        return Clarification.model_validate_json(row[0]) if row else None

    def clarifications(self, session_id, *, statuses: tuple[str, ...] | None = None) -> tuple[Clarification, ...]:
        if statuses is not None:
            if any(status not in ("pending", "confirmed", "ignored") for status in statuses):
                raise ValueError("invalid_clarification_status")
            if not statuses:
                return ()
            statuses = tuple(sorted(set(statuses)))

        with self._cache_lock:
            before_read = self._clarification_signatures.get(session_id)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            columns = self._clarification_columns(conn)
            if not columns:
                return ()
            query = "SELECT record_json FROM clarifications WHERE session_id=?"
            if "status" not in columns:
                rows = conn.execute(query + " ORDER BY rowid", (session_id,))
                items = (Clarification.model_validate_json(row[0]) for row in rows)
                return tuple(item for item in items if statuses is None or item.status in statuses)

            signature = tuple(conn.execute("""
                SELECT COUNT(*), COALESCE(MAX(rowid), 0),
                       COALESCE(SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN status='confirmed' THEN 1 ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN status='ignored' THEN 1 ELSE 0 END), 0)
                FROM clarifications WHERE session_id=?""", (session_id,)).fetchone())
            key = (session_id, statuses)
            with self._cache_lock:
                cached = self._clarification_cache.get(key)
                if cached is not None and cached[0] == signature:
                    return cached[1]
            if statuses is not None:
                query += " AND status IN (" + ",".join("?" for _ in statuses) + ")"
            rows = conn.execute(query + " ORDER BY rowid", (session_id, *(statuses or ())))
            result = tuple(Clarification.model_validate_json(row[0]) for row in rows)

        with self._cache_lock:
            current = self._clarification_signatures.get(session_id)
            if current is not before_read and current != signature:
                # A concurrent reader published a different transaction while we were reading.
                return result
            if current != signature:
                if current is not None:
                    for other in [k for k in self._clarification_cache if k[0] == session_id]:
                        del self._clarification_cache[other]
                self._clarification_signatures[session_id] = signature
            self._clarification_cache[key] = (signature, result)
        return result

    def clarification(self, session_id, proposal_id):
        with closing(self._connect()) as conn:
            item = (self._load_clarification(conn, session_id, proposal_id)
                    if self._clarification_columns(conn) else None)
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
            if "status" in self._clarification_columns(conn):
                conn.execute("UPDATE clarifications SET record_json=?, status=? WHERE session_id=? AND proposal_id=?",
                             (result.model_dump_json(), result.status, session_id, proposal_id))
            else:
                conn.execute("UPDATE clarifications SET record_json=? WHERE session_id=? AND proposal_id=?",
                             (result.model_dump_json(), session_id, proposal_id))
            return result
