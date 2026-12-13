"""Follow-ups built from what the candidate said. Pure functions: no database, no network."""
from apexhire import probe

INTRO = ("I'm a platform engineer with eight years of experience. At Acme I built a real-time fraud detection "
         "pipeline on Kafka that cut fraud losses by 30 percent, and before that I led the move of our billing "
         "service to Kubernetes. I enjoy owning reliability end to end and mentoring newer engineers.")


def test_intro_follow_up_quotes_the_project_the_candidate_named():
    result = probe.pick("intro", INTRO, 60)
    assert result["anchor_kind"] == "project"
    assert result["question"].startswith("Tell me more about the real-time fraud detection pipeline you built.")


def test_strong_answers_get_a_harder_follow_up_and_thin_ones_a_concrete_one():
    assert "rebuilt it today" in probe.pick("intro", INTRO, 90)["question"]
    assert probe.pick("intro", INTRO, 90)["angle"] == "push"
    assert probe.pick("intro", INTRO, 30)["angle"] == "clarify"


def test_a_number_is_said_back_with_what_it_measured():
    answer = ("We moved the build to cached layers and parallel test shards, and the result reduced deploy time by "
              "40 percent across all of our services within one quarter.")
    result = probe.pick("resume", answer, 60)
    assert result["question"].startswith("You mentioned reducing deploy time by 40 percent.")
    assert "measure" in result["question"]


def test_a_decision_keeps_the_alternative_that_was_turned_down():
    answer = ("I went with Postgres over MongoDB for the ledger because we needed transactions, and I designed the "
              "schema myself. It handled 5 million rows a day without problems for two years after launch.")
    result = probe.pick("resume", answer, 60)
    assert result["question"].startswith("You went with Postgres over MongoDB.")


def test_we_instead_of_i_gets_an_ownership_question():
    answer = ("we had a big outage with the payments database last year and we all jumped on a call and we rolled "
              "back the change and then we wrote a postmortem together and we added more alerts for next time")
    assert "personally" in probe.pick("behavioral", answer, 60)["question"]


def test_problems_are_said_back_in_the_second_person():
    answer = ("There was a memory leak in our Java service that took down checkout twice. I profiled the heap, found "
              "an unbounded cache, fixed it with an LRU limit and added an alert so we'd see it early.")
    question = probe.pick("behavioral", answer, 60)["question"]
    assert question.startswith("You mentioned a memory leak in your Java service.")


def test_coding_follow_up_asks_for_complexity_when_it_was_not_given():
    answer = ("I would use a hash map to count every word as I scan the document once, then use a heap of size "
              "five to keep the top five entries, and return them in order at the end of the scan.")
    assert "complexity" in probe.pick("coding", answer, 60)["question"]


def test_thin_answers_and_closing_questions_get_no_follow_up():
    assert probe.pick("intro", "I built a Kafka pipeline at Acme.", 60) is None
    assert probe.pick("closing", INTRO, 60) is None


def test_the_same_thing_is_never_probed_twice_and_results_are_deterministic():
    first = probe.pick("intro", INTRO, 60)
    second = probe.pick("intro", INTRO, 60, probed={first["anchor"]})
    assert second and second["anchor"] != first["anchor"]
    assert probe.pick("intro", INTRO, 60) == first


def test_acknowledgements_are_warm_and_never_a_grade():
    assert probe.acknowledgement("", 0, 0, False) == "That's okay. Let's keep going."
    for score in (10, 60, 95):
        for index in range(3):
            text = probe.acknowledgement(INTRO, score, index, False)
            assert text and not any(ch.isdigit() for ch in text)
    assert "follow" in probe.acknowledgement(INTRO, 60, 1, True).lower()
