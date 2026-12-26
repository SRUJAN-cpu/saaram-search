from app.retrieval import people

PAGES = [("Ada Weaver, who built the Loom Tower", "The Loom Tower is named after the engineer Ada Weaver (1801-1870)."),
         ("Loom Tower facts", "Designed by Ada Weaver. Her son Tom Weaver took over. Green Park is near.")]


def test_the_person_comes_from_the_pages():
    assert people.named("birth year of the engineer the Loom Tower is named for", PAGES)[0] == "Ada Weaver"
    assert people.named("Loom Tower", [("Green Park", "The Loom Tower stands in Green Park.")]) == []


def test_nobel_pages_of_the_person_and_the_year():
    pages = [("Zoë Łoom", "Zoë Müller died in 1958. She won the Nobel Prize in Chemistry in 1935.")]
    assert people.prize_pages("Nobel chemistry laureate birth", ["Zoë Müller"], pages) == [
        "https://www.nobelprize.org/prizes/chemistry/1935/muller/facts/",
        "https://www.nobelprize.org/prizes/chemistry/1935/zoe-muller/facts/",
        "https://www.nobelprize.org/prizes/chemistry/1935/summary/"]
    assert people.prize_pages("chemistry of wool", ["Zoë Müller"], pages) == []


def test_year_questions_want_the_sentence_with_the_event():
    from app.context import focus
    event = focus.event_in("Loom University year founded history")
    assert event.search("Loom University was founded in 1636.") and not event.search("In 1909 a president was named.")
    assert focus.event_in("Loom probe launch year").search("Launch\n\nAug. 25, 2003")
    assert focus.event_in("Loom University history") is None


def test_initials_without_a_space():
    pages = [("I.M. Weaver dies at 102", "The architect I.M. Weaver was born in 1917.")]
    assert people.named("birth year of the architect", pages)[0] == "I. M. Weaver"
