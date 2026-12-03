import unittest

from scripts.conferir_destinos_criativos_meta import conferir, numero_oferecido


class ConferenciaDeCartoes(unittest.TestCase):
    def test_principal_generico_e_dois_destinos_em_cartoes(self):
        cartoes = [
            {"link": "https://api.whatsapp.com/send/?phone=15555550101&text=privado"},
            {"link": "https://wa.me/15555550102"},
        ]
        pagina = {
            "ad_creatives": [
                {
                    "id": "123",
                    "link_url": "https://api.whatsapp.com/send",
                    "child_attachments": cartoes,
                }
            ],
            "next_cursor": "privado",
        }
        resposta = conferir(pagina)
        self.assertTrue(resposta["ha_proxima_pagina"])
        self.assertEqual(
            resposta["criativos"],
            [
                {
                    "criativo": "123",
                    "numeros_no_link_principal": [],
                    "numeros_nos_cartoes": [
                        {"posicao": 1, "numero_oferecido": "15555550101"},
                        {"posicao": 2, "numero_oferecido": "15555550102"},
                    ],
                }
            ],
        )

    def test_graph_e_conector(self):
        cartoes = [{"link": "https://wa.me/15555550101"}]
        registro = {
            "id": "123",
            "child_attachments": cartoes,
            "object_story_spec": {
                "link_data": {
                    "link": "https://wa.me/15555550102",
                    "child_attachments": cartoes,
                }
            },
        }
        resposta = conferir({"data": [registro]})
        self.assertFalse(resposta["ha_proxima_pagina"])
        self.assertEqual(len(resposta["criativos"][0]["numeros_nos_cartoes"]), 1)
        self.assertEqual(
            resposta["criativos"][0]["numeros_no_link_principal"], ["15555550102"]
        )

    def test_link_sem_prova(self):
        for link in (
            "https://wa.me.example.org/15555550101",
            "https://wa.me/?text=15555550101",
            "https://api.whatsapp.com/send?phone=123456789&phone=987654321",
            "http://wa.me/15555550101",
            "https://wa.me@outro.example/15555550101",
            "https://wa.me/message/ABCDE",
            "https://wa.me:abc/15555550101",
            None,
        ):
            with self.subTest(link=link):
                self.assertIsNone(numero_oferecido(link))

    def test_rejeita_origem_sem_lista_ou_id(self):
        for pagina in ({}, {"data": [{"id": 123}]}):
            with self.assertRaises(ValueError):
                conferir(pagina)
