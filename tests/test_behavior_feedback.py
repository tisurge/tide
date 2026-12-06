import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.app.application import Application
from tide.core.settings import write_json
from tide.app.web_feed import WebFeedService
from tide.recommendation.reading.behavior_feedback import signal, strength, history, adjustment, rank, report, HALF_LIFE


def card(n, title='robot motion', **extra):
    return {'id': 'idea-'+f'{n:024x}', 'title': title, 'hook': title,
            'externalReferences': [{'source': 'Lab', 'title': title, 'web_id': str(n)}], **extra}


class BehaviorTests(unittest.TestCase):
    def test_retry_decay_and_bounds(self):
        c = card(1); state = {'cards': [c]}
        signal(state,c['id'],'selection','selected',100)
        signal(state,c['id'],'selection','selected',200)
        self.assertEqual(len(state['feedbackEvents']),1)
        self.assertAlmostEqual(strength(state,c,100+HALF_LIFE),.05)
        for i in range(2,100):
            other=card(i);state['cards'].append(other)
            signal(state,other['id'],'feedback','saved',100)
        self.assertLessEqual(adjustment(card(200),history(state,100))['score'],.15)

    def test_soft_negative_and_exploration_preserve_all_candidates(self):
        old=card(1);state={'cards':[old]}
        signal(state,old['id'],'feedback','dismissed',100)
        candidates=[card(i) for i in range(2,12)]
        result=rank(candidates,state,now=100)
        self.assertEqual({c['id'] for c in result},{c['id'] for c in candidates})
        self.assertLess(adjustment(candidates[0],history(state,100))['score'],0)
        # Explicit preference tiers always precede behavior.
        chosen=candidates[-1]
        self.assertEqual(rank(candidates,state,lambda c: int(c is chosen),100)[0],chosen)

    def test_application_selection_and_cli_feedback_share_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Application(tmp);c=card(1,task={'purpose':'useful'})
            app.feed.save({'cards':[c]})
            app.get(c['id']);app.start(c['id']);app.get(c['id'])
            self.assertEqual(app.feed.state()['behavior'][c['id']]['selection']['value'],'started')
            app.feedback(c['id'],'adopted')
            self.assertGreater(app.feed.past(app.feed.cards())[0]['behaviorSignal'],.7)
            self.assertTrue(app.history()['behavior']['events'])

    def test_web_rating_engagement_and_cli_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Application(tmp);c=card(1,deliveredAt=time.time());app.feed.save({'cards':[c]})
            web=WebFeedService(app)
            web.feedback(c['id'],'saved')
            web.rate(c['id'],'useful')
            self.assertGreater(app.feed.past(app.feed.cards())[0]['behaviorSignal'],.99)
            app.feedback(c['id'],'clear')
            self.assertAlmostEqual(app.feed.past(app.feed.cards())[0]['behaviorSignal'],.6,places=3)
            web.rate(c['id'],'')
            self.assertEqual(strength(app.feed.state(),c),0)
            events=len(app.feed.state().get('feedbackEvents',[]))
            web.public()
            self.assertEqual(len(app.feed.state().get('feedbackEvents',[])),events)

    def test_dimensions_and_dashboard_delta(self):
        c=card(1);candidate=card(2);state={'cards':[c,candidate]}
        signal(state,c['id'],'feedback','saved')
        r=report(state);row=r['candidates'][1]
        self.assertGreater(row['score'],row['beforeLastFeedback'])
        self.assertTrue(all(v>0 for v in row['parts'].values()))
        event=r['events'][0]
        self.assertEqual(event['beforeSignal'],0)
        self.assertEqual(event['afterSignal'],1)
        artifact=card(3,task={'purpose':'fun'})
        self.assertEqual(adjustment(artifact,history(state))['parts']['type'],0)

    def test_actual_engagement_excludes_prefilled_opening(self):
        from tide.recommendation.reading.behavior_feedback import observe
        from test_feedback_loop import handed_off
        c=card(1);state={'cards':[c]}
        session=handed_off(('Why does this happen?', '2026-09-28T10:05:00+00:00'))
        # Fixture origin must point to our delivered card.
        session['originTopicId']=c['id']
        observe(state,[session])
        self.assertEqual(state['behavior'][c['id']]['engagement']['value'],'engaged')

    def test_cached_ranking_moves_related_card_without_losing_others(self):
        old=card(1);state={'cards':[old]}
        for i in range(10):
            c=card(100+i);state['cards'].append(c);signal(state,c['id'],'feedback','saved',100)
        candidates=[card(2,'volcano travel',task={'purpose':'fun'}),card(3)]
        result=rank(candidates,state,now=100)
        self.assertEqual(result[0]['id'],candidates[1]['id'])
        self.assertEqual(len(result),2)

    def test_todo_completion_is_soft_signal_not_type_exclusion(self):
        c={'id':'todo-one','title':'robot motion'};state={'cards':[],'todos':{c['id']:c}}
        signal(state,c['id'],'outcome','done',100)
        target={'id':'todo-two','title':'robot motion'}
        self.assertGreater(adjustment(target,history(state,100))['score'],0)
        self.assertEqual(rank([target],state,now=100),[target])


    def test_cli_followup_preserves_task_outcome(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as tmp:
            app=Application(tmp);c=card(1,task={'purpose':'useful'},outcome='adopted')
            app.feed.save({'cards':[c]})
            run=subprocess.run([sys.executable,'cli.py','--data-dir',tmp,'feedback',c['id'],'engaged'],capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(app.feed.get(c['id'])['outcome'],'adopted')
            self.assertEqual(app.feed.state()['behavior'][c['id']]['engagement']['value'],'engaged')


    def test_legacy_web_evidence_is_used_without_server_or_mutation(self):
        c=card(1);state={'cards':[c],'web':{'ratings':{c['id']:{'value':'useful','at':100}}}}
        original=json.dumps(state)
        self.assertAlmostEqual(strength(state,c,100+HALF_LIFE),.3)
        self.assertEqual(json.dumps(state),original)


    def test_web_persistence_does_not_refresh_legacy_votes(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Application(tmp)
            c=card(1,feedback='saved',deliveredAt=100)
            app.feed.save({'cards':[c],'web':{'ratings':{c['id']:{'value':'useful','at':100}}}})
            WebFeedService(app).public()
            state=app.feed.state()
            self.assertFalse(state.get('feedbackEvents'))
            self.assertLess(strength(state,c,100+2*HALF_LIFE),.3)

    def test_same_batch_unselected_weak_negative_and_multi_pick_clearing(self):
        from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            req = app.request({'project': tmp, 'history': 'off', 'external': 'off', 'language': 'en'})
            scope = app.feed.scope(req)
            cards = [
                card(10, 'SQLite WAL checkpoint latency', category='systems', createdAt='2026-10-20T00:00:00Z', cacheScope=scope, validUntil=time.time() + 3600, presentation='SQLite WAL checkpoint latency'),
                card(11, 'Medieval stained glass cobalt', category='history', createdAt='2026-10-20T00:00:00Z', cacheScope=scope, validUntil=time.time() + 3600, presentation='Medieval stained glass cobalt'),
                card(12, 'Acoustic metamaterial baffles', category='physics', createdAt='2026-10-20T00:00:00Z', cacheScope=scope, validUntil=time.time() + 3600, presentation='Acoustic metamaterial baffles', task={'purpose': 'useful'}, taskPolicyVersion=TASK_POLICY_VERSION),
                card(13, 'Oceanic thermohaline circulation', category='earth', createdAt='2026-10-20T00:00:00Z', cacheScope=scope, validUntil=time.time() + 3600, presentation='Oceanic thermohaline circulation'),
            ]
            app.feed.save({'cards': cards})
            shown = app.recommend({'project': tmp, 'history': 'off', 'external': 'off', 'language': 'en', 'count': 4}, 'batch-1', refill=False)
            self.assertEqual(len(shown['cards']), 4)
            app.feedback(cards[3]['id'], 'liked')

            selected = app.get(cards[0]['id'], agent='cursor', project=tmp)
            self.assertEqual(selected['selectionRef'], f"[tide-card:{cards[0]['id']}]")
            state = app.feed.state()
            self.assertEqual(state['behavior'][cards[0]['id']]['selection']['value'], 'selected')
            self.assertEqual(state['behavior'][cards[1]['id']]['batchSkip']['value'], 'unselected')
            self.assertEqual(state['behavior'][cards[2]['id']]['batchSkip']['value'], 'unselected')
            # Explicitly liked card is never penalized by sibling batch skip.
            self.assertNotIn('batchSkip', state['behavior'][cards[3]['id']])
            # Unselected penalty is mild compared with explicit notUseful/dismissed.
            self.assertGreater(strength(state, cards[1]), -0.1)
            self.assertLess(strength(state, cards[1]), 0)

            # Selecting a second card from the same batch clears its prior batchSkip.
            app.start(cards[2]['id'], agent='cursor', project=tmp)
            state = app.feed.state()
            self.assertNotIn('batchSkip', state['behavior'][cards[2]['id']])
            self.assertEqual(state['behavior'][cards[2]['id']]['selection']['value'], 'started')
            self.assertGreater(strength(state, cards[2]), 0.15)

    def test_skill_mode_session_scan_links_selection_followups_and_code_edits_without_markers(self):
        from datetime import datetime, timezone
        from tide.core.providers import ModelClient
        from tide.recommendation.reading.behavior_feedback import observe

        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            now = datetime(2025, 11, 22, 8, 26, 35, tzinfo=timezone.utc).timestamp()
            c1 = card(21, 'SQLite WAL checkpoint starvation under concurrent readers')
            c2 = card(22, 'Build a deterministic flaky test bisector', task={'purpose': 'useful'})
            app.feed.save({'cards': [c1, c2]})
            with patch('tide.recommendation.reading.behavior_feedback.time.time', return_value=now):
                app.get(c1['id'], agent='cursor', project=tmp)

            # 1. Glance: assistant expands the selected card after the numbered menu, zero follow-ups yet.
            menu = '1. SQLite WAL checkpoint starvation under concurrent readers\n2. Build a deterministic flaky test bisector'
            session_glance = {
                'id': 'session-' + '1' * 24,
                'source': 'Cursor',
                'cwd': tmp,
                'updated': '2025-11-22T08:30:00+00:00',
                'messages': [
                    {'role': 'user', 'text': '/tide', 'timestamp': '2025-11-22T08:26:00+00:00'},
                    {'role': 'assistant', 'text': menu, 'timestamp': '2025-11-22T08:26:10+00:00'},
                    {'role': 'user', 'text': '1', 'timestamp': '2025-11-22T08:26:30+00:00'},
                    {'role': 'assistant', 'text': 'SQLite WAL checkpoint starvation happens when overlapping read snapshots pin older frames.', 'timestamp': '2025-11-22T08:26:45+00:00'},
                ],
                'codeEdits': 0,
            }
            with patch.object(ModelClient, '__call__', side_effect=AssertionError('No LLM calls allowed')):
                state = app.feed.state()
                self.assertTrue(observe(state, [session_glance]))
                self.assertEqual(state['behavior'][c1['id']]['engagement']['value'], 'glance')

                # 2. Engaged: user asks a substantive follow-up question in the same chat window.
                session_engaged = {
                    **session_glance,
                    'updated': '2025-11-22T08:35:00+00:00',
                    'messages': [
                        *session_glance['messages'],
                        {'role': 'user', 'text': 'How does RESTART mode differ from TRUNCATE when readers keep opening new transactions?', 'timestamp': '2025-11-22T08:28:00+00:00'},
                        {'role': 'assistant', 'text': 'RESTART blocks new writers and waits for readers to finish.', 'timestamp': '2025-11-22T08:28:20+00:00'},
                    ],
                }
                self.assertTrue(observe(state, [session_engaged]))
                self.assertEqual(state['behavior'][c1['id']]['engagement']['value'], 'engaged')
                c1_rows_before = state['web']['engagement'][c1['id']]
                self.assertEqual(len(c1_rows_before), 1)
                self.assertEqual(next(iter(c1_rows_before.values()))['followups'], 1)

                # 3. A later /tide invocation in the same window stops counting turns toward c1, while c2 reaches deep via follow-ups + codeEdits.
                app.feed.save(state)
                with patch('tide.recommendation.reading.behavior_feedback.time.time', return_value=now + 300):
                    app.start(c2['id'], agent='cursor', project=tmp)
                state = app.feed.state()
                session_two_cards = {
                    **session_engaged,
                    'updated': '2025-11-22T09:00:00+00:00',
                    'codeEdits': 3,
                    'messages': [
                        *session_engaged['messages'],
                        {'role': 'user', 'text': '/tide', 'timestamp': '2025-11-22T08:31:00+00:00'},
                        {'role': 'assistant', 'text': 'Starting task: Build a deterministic flaky test bisector in workspace.', 'timestamp': '2025-11-22T08:31:45+00:00'},
                        {'role': 'user', 'text': 'Use seeded RNG capture and binary search over test ordering.', 'timestamp': '2025-11-22T08:33:00+00:00'},
                        {'role': 'assistant', 'text': 'Implemented seeded runner.', 'timestamp': '2025-11-22T08:35:00+00:00'},
                        {'role': 'user', 'text': 'Now add minimal subset shrinking once a failing pair is isolated.', 'timestamp': '2025-11-22T08:37:00+00:00'},
                        {'role': 'assistant', 'text': 'Added delta debugging.', 'timestamp': '2025-11-22T08:40:00+00:00'},
                    ],
                }
                self.assertTrue(observe(state, [session_two_cards]))
                self.assertEqual(state['behavior'][c1['id']]['engagement']['value'], 'engaged')
                self.assertEqual(state['behavior'][c2['id']]['engagement']['value'], 'deep')
                # Selecting a 2nd card in the same chat must NOT double-count c1!
                self.assertEqual(len(state['web']['engagement'][c1['id']]), 1)
                self.assertEqual(len(state['web']['engagement'][c2['id']]), 1)

    def test_delivery_transcript_engagement_captures_picks_without_tide_get_and_ignores_unrelated_numbers(self):
        from datetime import datetime, timezone
        from tide.recommendation.reading.behavior_feedback import observe

        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            delivered_at = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc).timestamp()
            c1 = card(31, 'SQLite WAL checkpoint starvation under concurrent readers')
            c2 = card(32, 'Timeout cascade routing saves GPU hours for coding agents')
            c3 = card(33, 'Interactive token budget visualizer single HTML playground')
            delivery = {
                'deliveredAt': delivered_at,
                'request': {'project': tmp, 'execution': {'agent': 'codex'}},
                'result': {'cards': [
                    {'id': c1['id'], 'title': c1['title']},
                    {'id': c2['id'], 'title': c2['title']},
                    {'id': c3['id'], 'title': c3['title']},
                ]},
            }
            app.feed.save({'cards': [c1, c2, c3], 'deliveries': {'req-deliv-1': delivery}})
            menu = (
                f"1. {c1['title']}\n\n"
                f"2. {c2['title']}\n\n"
                f"3. {c3['title']}"
            )
            # Case 1: User picks "2" without host agent ever calling `tide get`, then asks a follow-up.
            sess_pick = {
                'id': 'codex-pick-' + 'a' * 20,
                'source': 'Codex',
                'cwd': tmp,
                'updated': '2026-11-28T10:15:00+00:00',
                'messages': [
                    {'role': 'user', 'text': '/tide', 'timestamp': '2026-11-28T09:59:55+00:00'},
                    {'role': 'assistant', 'text': menu, 'timestamp': '2026-11-28T10:00:05+00:00'},
                    {'role': 'user', 'text': '2', 'timestamp': '2026-11-28T10:00:20+00:00'},
                    {'role': 'assistant', 'text': 'Timeout cascade runs a small model first and escalates on timeout.', 'timestamp': '2026-11-28T10:00:35+00:00'},
                    {'role': 'user', 'text': 'How sensitive are the GPU savings to the timeout threshold on SWE-bench tasks?', 'timestamp': '2026-11-28T10:02:00+00:00'},
                    {'role': 'assistant', 'text': 'A 120s cutoff captures most savings without losing accuracy.', 'timestamp': '2026-11-28T10:02:20+00:00'},
                ],
                'codeEdits': 0,
            }
            # Case 2: User asks an unrelated question containing a numeral ("Slay the Spire 2 release date").
            sess_unrelated = {
                'id': 'codex-unrel-' + 'b' * 20,
                'source': 'Codex',
                'cwd': tmp,
                'updated': '2026-11-28T10:20:00+00:00',
                'messages': [
                    {'role': 'user', 'text': '/tide', 'timestamp': '2026-11-28T10:05:00+00:00'},
                    {'role': 'assistant', 'text': menu, 'timestamp': '2026-11-28T10:05:05+00:00'},
                    {'role': 'user', 'text': 'Slay the Spire 2 next update date?', 'timestamp': '2026-11-28T10:06:00+00:00'},
                    {'role': 'assistant', 'text': 'Mega Crit has not announced the exact patch date.', 'timestamp': '2026-11-28T10:06:10+00:00'},
                ],
                'codeEdits': 0,
            }
            # Case 3: User directly references card 3 by title keywords instead of a number.
            sess_title = {
                'id': 'codex-title-' + 'c' * 20,
                'source': 'Codex',
                'cwd': tmp,
                'updated': '2026-11-28T10:25:00+00:00',
                'messages': [
                    {'role': 'user', 'text': '/tide', 'timestamp': '2026-11-28T10:10:00+00:00'},
                    {'role': 'assistant', 'text': menu, 'timestamp': '2026-11-28T10:10:05+00:00'},
                    {'role': 'user', 'text': 'Tell me more about the interactive token budget visualizer playground.', 'timestamp': '2026-11-28T10:11:00+00:00'},
                    {'role': 'assistant', 'text': 'Here is how the token budget visualizer playground can be structured.', 'timestamp': '2026-11-28T10:11:15+00:00'},
                ],
                'codeEdits': 0,
            }
            state = app.feed.state()
            self.assertTrue(observe(state, [sess_pick, sess_unrelated, sess_title]))
            self.assertNotIn(c1['id'], state.get('behavior', {}))
            self.assertEqual(state['behavior'][c2['id']]['engagement']['value'], 'engaged')
            self.assertEqual(state['behavior'][c3['id']]['engagement']['value'], 'engaged')
            self.assertEqual(len(state['web']['engagement'][c2['id']]), 1)
            self.assertEqual(len(state['web']['engagement'][c3['id']]), 1)

    def test_delivery_engagement_multi_batch_rescan_keeps_stable_key_and_merges_legacy_hash_d(self):
        from datetime import datetime, timezone
        from tide.recommendation.reading.behavior_feedback import observe
        from tide.recommendation.reading.engagement import card_engagement

        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            t1 = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc).timestamp()
            t2 = datetime(2026, 11, 28, 10, 10, 0, tzinfo=timezone.utc).timestamp()
            c1 = card(41, 'SQLite WAL checkpoint starvation under concurrent readers')
            c2 = card(42, 'Timeout cascade routing saves GPU hours for coding agents')
            c3 = card(43, 'Lock-free ring buffers for high-throughput telemetry')
            c4 = card(44, 'Zero-copy Arrow IPC memory mapping patterns')
            deliveries = {
                'req-b1': {
                    'deliveredAt': t1,
                    'request': {'project': tmp, 'execution': {'agent': 'codex'}},
                    'result': {'cards': [{'id': c1['id'], 'title': c1['title']}, {'id': c2['id'], 'title': c2['title']}]},
                },
                'req-b2': {
                    'deliveredAt': t2,
                    'request': {'project': tmp, 'execution': {'agent': 'codex'}},
                    'result': {'cards': [{'id': c3['id'], 'title': c3['title']}, {'id': c4['id'], 'title': c4['title']}]},
                },
            }
            app.feed.save({'cards': [c1, c2, c3, c4], 'deliveries': deliveries})
            menu1 = f"1. {c1['title']}\n\n2. {c2['title']}"
            menu2 = f"1. {c3['title']}\n\n2. {c4['title']}"
            sid = 'codex-multi-' + 'x' * 16

            # Round 1: pick card 1 from batch 1 and scan.
            sess_r1 = {
                'id': sid, 'source': 'Codex', 'cwd': tmp,
                'updated': '2026-11-28T10:05:00+00:00',
                'messages': [
                    {'role': 'user', 'text': '/tide', 'timestamp': '2026-11-28T09:59:55+00:00'},
                    {'role': 'assistant', 'text': menu1, 'timestamp': '2026-11-28T10:00:05+00:00'},
                    {'role': 'user', 'text': '1', 'timestamp': '2026-11-28T10:00:20+00:00'},
                    {'role': 'assistant', 'text': 'WAL checkpoint starvation happens with long read transactions.', 'timestamp': '2026-11-28T10:00:35+00:00'},
                ],
                'codeEdits': 0,
            }
            state = app.feed.state()
            self.assertTrue(observe(state, [sess_r1]))
            self.assertEqual(len(card_engagement(state['web']['engagement'][c1['id']])['sessions']), 1)

            # Round 2: same chat invokes /tide again for batch 2, picks card 4, and rescans.
            sess_r2 = {
                **sess_r1,
                'updated': '2026-11-28T10:15:00+00:00',
                'messages': [
                    *sess_r1['messages'],
                    {'role': 'user', 'text': '/tide', 'timestamp': '2026-11-28T10:09:55+00:00'},
                    {'role': 'assistant', 'text': menu2, 'timestamp': '2026-11-28T10:10:05+00:00'},
                    {'role': 'user', 'text': '2', 'timestamp': '2026-11-28T10:10:20+00:00'},
                    {'role': 'assistant', 'text': 'Arrow IPC uses aligned buffers for zero-copy mmap.', 'timestamp': '2026-11-28T10:10:35+00:00'},
                ],
            }
            self.assertTrue(observe(state, [sess_r2]))
            # Card 1 must still have exactly 1 session (never jumped from 1 to 2!).
            self.assertEqual(len(card_engagement(state['web']['engagement'][c1['id']])['sessions']), 1)
            self.assertEqual(len(card_engagement(state['web']['engagement'][c4['id']])['sessions']), 1)

    def test_delivery_and_skill_engagement_key_stays_stable_before_and_after_assistant_reply(self):
        from datetime import datetime, timezone
        from tide.recommendation.reading.behavior_feedback import observe, record_selection
        from tide.recommendation.reading.engagement import card_engagement
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            t1 = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc).timestamp()
            c1 = card(1, 'SQLite WAL checkpoint starvation mechanics', category='系统架构', topic='sqlite')
            c2 = card(2, 'Zig comptime reflection tradeoffs', category='工程实践', topic='zig')
            deliveries = {
                'req-pre-post': {
                    'deliveredAt': t1,
                    'request': {'project': tmp, 'execution': {'agent': 'codex'}},
                    'result': {'cards': [{'id': c1['id'], 'title': c1['title']}, {'id': c2['id'], 'title': c2['title']}]},
                },
            }
            app.feed.save({'cards': [c1, c2], 'deliveries': deliveries})
            menu = f"1. {c1['title']}\n\n2. {c2['title']}"
            sid = 'codex-pre-post-reply'

            # Scan 1 (delivery path): user just typed "1", assistant hasn't replied yet.
            sess_before = {
                'id': sid,
                'source': 'Codex',
                'cwd': tmp,
                'updated': '2026-11-28T10:00:25+00:00',
                'messages': [
                    {'role': 'user', 'text': '/tide', 'timestamp': '2026-11-28T09:59:55+00:00'},
                    {'role': 'assistant', 'text': menu, 'timestamp': '2026-11-28T10:00:05+00:00'},
                    {'role': 'user', 'text': '1', 'timestamp': '2026-11-28T10:00:20+00:00'},
                ],
                'codeEdits': 0,
            }
            state = app.feed.state()
            self.assertTrue(observe(state, [sess_before]))
            keys_before = set(state['web']['engagement'][c1['id']])
            self.assertEqual(len(card_engagement(state['web']['engagement'][c1['id']])['sessions']), 1)

            # Scan 2 (delivery path): assistant finishes replying at index 3, rescan same chat.
            sess_after = {
                **sess_before,
                'updated': '2026-11-28T10:01:00+00:00',
                'messages': [
                    *sess_before['messages'],
                    {'role': 'assistant', 'text': 'WAL checkpoint starvation happens with long read transactions.', 'timestamp': '2026-11-28T10:00:35+00:00'},
                ],
            }
            observe(state, [sess_after])
            self.assertEqual(set(state['web']['engagement'][c1['id']]), keys_before)
            self.assertEqual(len(card_engagement(state['web']['engagement'][c1['id']])['sessions']), 1)

            # Same check for skill_session_engagements (pre-reply vs post-reply).
            record_selection(app.feed, c2['id'], 'selected', now=t1 + 10, agent='codex', project=tmp)
            state2 = app.feed.state()
            sid2 = 'codex-skill-pre-post'
            skill_before = {
                'id': sid2,
                'source': 'Codex',
                'cwd': tmp,
                'updated': '2026-11-28T10:00:25+00:00',
                'messages': [
                    {'role': 'user', 'text': f"展开看看 {c2['title']} [{c2['id']}]", 'timestamp': '2026-11-28T10:00:20+00:00'},
                ],
                'codeEdits': 0,
            }
            self.assertTrue(observe(state2, [skill_before]))
            skill_keys_before = set(state2['web']['engagement'][c2['id']])
            skill_after = {
                **skill_before,
                'updated': '2026-11-28T10:00:45+00:00',
                'messages': [
                    *skill_before['messages'],
                    {'role': 'assistant', 'text': 'Zig comptime executes arbitrary type reflection at compile time.', 'timestamp': '2026-11-28T10:00:40+00:00'},
                ],
            }
            observe(state2, [skill_after])
            self.assertEqual(set(state2['web']['engagement'][c2['id']]), skill_keys_before)
            self.assertEqual(len(card_engagement(state2['web']['engagement'][c2['id']])['sessions']), 1)


