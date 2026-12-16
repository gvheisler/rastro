import json

import httpx
import pytest

from rastro.agent.prompt import system_prompt
from rastro.agent.run import Agent, unverified_numbers
from rastro.rag import Library, Passage, unverified_citations
from rastro.rag.citations import cited_articles
from rastro.rag.corpus import load_passages, parse_document, split_article
from rastro.rag.dense import EmbeddingError, OllamaEmbedder, load_vectors, save_vectors
from rastro.rag.evaluate import Case, evaluate
from rastro.rag.lexical import BM25, tokenize
from rastro.rag.retriever import fuse
from support import ScriptedLLM, call, say, sql

DOCUMENT = """---
id: norma
titulo: Norma de teste
apelido: NT 1
url: https://example.org/norma
---

## Art. 1º
Considera-se empenho o ato que cria obrigação de pagamento.

## Art. 2º
As transferências especiais são repassadas sem convênio, e 70% vão para investimento.

## Art. 3º — Impedimentos
Não haverá execução obrigatória nos casos de impedimento de ordem técnica.
"""


@pytest.fixture
def passages():
    return parse_document(DOCUMENT, "norma.md")


def test_each_article_is_a_citable_passage(passages):
    assert [p.artigo for p in passages] == ["Art. 1º", "Art. 2º", "Art. 3º — Impedimentos"]
    assert passages[2].ref == "norma#Art. 3º"
    assert passages[0].label == "NT 1, Art. 1º"
    assert passages[0].url == "https://example.org/norma"


def test_a_document_without_front_matter_is_refused():
    with pytest.raises(ValueError, match="front matter"):
        parse_document("## Art. 1º\ntexto", "x.md")


def test_long_articles_are_split_and_keep_their_opening_line():
    caput = "Art. 5º As emendas obedecem ao seguinte:"
    body = "\n".join([caput] + [f"inciso {n} " + "palavra " * 30 for n in range(12)])
    chunks = split_article(body, limit=600)
    assert len(chunks) > 1
    assert all(len(chunk) <= 600 for chunk in chunks)
    assert all(chunk.startswith(caput) for chunk in chunks)
    assert "inciso 11" in chunks[-1]


def test_one_paragraph_longer_than_the_limit_is_cut_between_words():
    chunks = split_article("palavra " * 200, limit=300)
    assert all(len(chunk) <= 300 for chunk in chunks)
    assert " ".join(chunks).count("palavra") >= 200


def test_inflections_share_a_token():
    assert tokenize("pagos") == tokenize("pago") == tokenize("pagar")
    assert tokenize("impedimentos") == tokenize("impedido")
    assert tokenize("o art. 166-A") == ["art", "166-a"]


def test_colloquial_terms_find_the_legal_wording(passages):
    ranked = BM25([p.search_text for p in passages]).rank("o que é emenda pix?")
    assert passages[ranked[0][0]].artigo == "Art. 2º"


def test_nothing_in_common_means_nothing_found(passages):
    assert Library(passages).search("futebol") == []


def test_an_article_asked_by_number_comes_first(passages):
    assert Library(passages).search("o art. 3 fala de empenho?")[0].artigo.startswith("Art. 3º")


def test_one_long_article_takes_one_place(passages):
    parts = [Passage("n", "NT 1", "t", "https://x", "Art. 1º", f"empenho {i}") for i in range(5)]
    assert len(Library(parts + passages[1:]).search("empenho", k=3)) == 1


def test_the_article_that_the_passages_are_built_on_is_brought_in():
    def part(doc, artigo, text):
        return Passage(doc, doc, "t", "https://x", artigo, text)

    norms = [
        part("lei", f"Art. {n}º", "empenho do art. 166-A da Constituição Federal") for n in (1, 2)
    ]
    norms.append(part("lei", "Art. 3º", "empenho"))
    constitution = part("cf-1988", "Art. 166-A", "Emendas individuais.")
    found = Library([*norms, constitution]).search("empenho", k=3)
    assert [p.ref for p in found] == ["lei#Art. 3º", "lei#Art. 1º", "cf-1988#Art. 166-A"]


def test_rank_fusion_prefers_what_both_lists_rank_well():
    assert fuse([0, 1, 2], [1, 3, 0])[:2] == [1, 0]


class FakeEmbedder:
    model = "fake"

    def __init__(self, broken=False):
        self.broken = broken

    def embed(self, texts):
        if self.broken:
            raise EmbeddingError("down")
        words = ("empenho", "especiais", "impedimento")
        return [[float(word in text.lower()) for word in words] for text in texts]


def test_search_by_meaning_uses_the_index_and_reports_it(passages, tmp_path):
    file = tmp_path / "vectors.json"
    library = Library(passages, FakeEmbedder(), file)
    assert not library.indexed
    assert library.build_index() == 3
    again = Library(passages, FakeEmbedder(), file)
    assert again.indexed and again.build_index() == 0
    found, used = again.search_with_mode("impedimento")
    assert used == "dense" and found[0].artigo.startswith("Art. 3º")
    assert again.search_with_mode("impedimento", mode="hybrid")[1] == "hybrid"


def test_search_falls_back_to_words_when_the_embedder_is_down(passages, tmp_path):
    file = tmp_path / "vectors.json"
    Library(passages, FakeEmbedder(), file).build_index()
    found, used = Library(passages, FakeEmbedder(broken=True), file).search_with_mode("empenho")
    assert used == "lexical" and found[0].artigo == "Art. 1º"


def test_vectors_of_another_model_are_ignored(tmp_path):
    file = tmp_path / "vectors.json"
    save_vectors(file, "one", {"a": [0.5, -0.25]})
    assert load_vectors(file, "one") == {"a": [0.5, -0.25]}
    assert load_vectors(file, "two") == {}


def test_embedder_asks_for_the_cpu_and_normalizes():
    seen = {}

    def reply(request):
        seen.update(json.loads(request.content), url=str(request.url))
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0]]})

    embedder = OllamaEmbedder("http://host:11434/v1", "m", transport=httpx.MockTransport(reply))
    assert embedder.embed(["x"]) == [[0.6, 0.8]]
    assert seen["url"] == "http://host:11434/api/embed"
    assert seen["options"] == {"num_gpu": 0}


def test_evaluation_counts_only_answerable_questions(passages):
    cases = [
        Case("R1", "o que é empenho?", ("norma#Art. 1º",)),
        Case("R2", "futebol", ("norma#Art. 2º",)),
        Case("R3", "sem resposta", ()),
    ]
    score = evaluate(Library(passages), cases, "lexical")
    assert (score.cases, score.hit, score.mrr, score.misses) == (2, 0.5, 0.5, ("R2",))


def test_cited_articles_are_read_in_the_usual_forms():
    text = "Veja os arts. 165 e 166-A, o art. 9º e o artigo 58 da lei."
    assert cited_articles(text) == ["165", "166-A", "9", "58"]


def test_a_citation_outside_the_passages_is_flagged(passages):
    assert unverified_citations("Pelo art. 2º e pelo art. 99.", passages) == ("99",)


def test_numbers_quoted_from_the_norms_count_as_verified(passages):
    assert unverified_numbers("70% vão para investimento.", (), passages) == ()
    assert unverified_numbers("85% vão para investimento.", (), passages) == ("85",)


def law(query):
    return call("search_law", query=query)


def agent_with_law(readonly, passages, *completions):
    llm = ScriptedLLM(*completions)
    return Agent(llm, readonly, library=Library(passages)), llm


def test_a_question_about_the_rules_is_answered_from_the_norms(readonly, passages):
    agent, llm = agent_with_law(
        readonly, passages, law("empenho"), say("Empenho cria obrigação (art. 1º).")
    )
    answer = agent.ask("O que é empenho?")
    assert answer.status == "answered" and answer.sql is None
    assert answer.passages[0].artigo == "Art. 1º"
    assert answer.unverified_citations == () and answer.unverified_numbers == ()
    assert [step.kind for step in answer.trace] == ["understand", "law", "answer", "verify"]
    tool_message = llm.calls[1][-1]
    assert tool_message["role"] == "tool" and "[NT 1, Art. 1º]" in tool_message["content"]


def test_data_and_norms_can_be_answered_together(readonly, passages):
    agent, _ = agent_with_law(
        readonly,
        passages,
        law("transferências especiais"),
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("São 70% para investimento (art. 2º)."),
    )
    answer = agent.ask("Quantas emendas há e o que a lei diz sobre transferências especiais?")
    assert answer.status == "answered" and answer.sql and answer.passages
    assert answer.unverified_numbers == ()


def test_without_a_library_the_tool_and_its_rules_do_not_exist(readonly):
    agent = Agent(ScriptedLLM(law("x"), say("?"), say("?")), readonly)
    assert "search_law" not in system_prompt(readonly)
    assert agent.ask("O que é empenho?").status == "failed"


def test_the_prompt_with_the_rules_stays_small(readonly):
    prompt = system_prompt(readonly, law=True)
    assert "search_law" in prompt
    assert len(prompt) <= 16800


def test_every_passage_of_the_corpus_fits_the_context():
    passages = load_passages()
    assert all(len(p.text) <= 1200 for p in passages)
    assert all(p.url.startswith("https://") for p in passages)
    assert isinstance(passages, list) and all(isinstance(p, Passage) for p in passages)


def test_a_long_article_reaches_the_model_whole_when_it_fits():
    body = "\n".join(["Art. 9º Abertura."] + [f"inciso {n} " + "texto " * 40 for n in range(9)])
    parts = [
        Passage("n", "NT", "t", "https://x", "Art. 9º", chunk)
        for chunk in split_article(body, limit=600)
    ]
    [found] = Library(parts).search("inciso 8")
    assert "inciso 0" in found.text and "inciso 8" in found.text
    assert found.text.count("Art. 9º Abertura.") == 1


def test_a_second_search_brings_new_passages(readonly, passages):
    many = [Passage("n", "NT", "t", "https://x", f"Art. {n}º", "empenho") for n in range(1, 7)] + [
        Passage("n", "NT", "t", "https://x", "Art. 8º", "restos")
    ]
    agent, llm = agent_with_law(readonly, many, law("empenho"), law("restos"), say("ok"))
    answer = agent.ask("empenho")
    assert "n#Art. 8º" in [p.ref for p in answer.passages]


def test_a_percentage_after_an_article_is_not_an_article():
    assert cited_articles("Pelo art. 166-A, 70% das transferências") == ["166-A"]


def test_amounts_written_in_words_are_checked_in_full(passages):
    norm = [Passage("n", "NT", "t", "https://x", "Art. 1º", "até R$ 2.500.000,00")]
    assert unverified_numbers("até R$ 2,5 milhões", (), norm) == ()
    assert unverified_numbers("até R$ 3,5 milhões", (), norm) == ("3,5",)
