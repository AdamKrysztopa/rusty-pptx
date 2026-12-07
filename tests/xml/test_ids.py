"""The ID table libxml2 keeps while it builds the tree: `xml:id` values and attributes the DTD
types as ID must be unique, and an `xml:id` must be an NCName by the character classes of XML
1.0 fourth edition. Entity content and values that still hold an entity reference are not
registered. The DTD side: default values must fit the declared type, and a redefined attribute
is a warning, which can follow an error and so let the document through.

`RUSTY_PPTX_ID_DOCS` sets how many generated documents `test_generated_documents` compares."""

from __future__ import annotations

import os
import random
import subprocess
import sys
import time
from typing import ClassVar

import pytest
from xmlsupport import REPO, lxml_outcome, native_outcome

pytestmark = pytest.mark.hooks

CASES = [
    b'<r><a xml:id="i1"/><d xml:id="i1"/></r>',
    b'<r xml:id="i1"><d xml:id="i1"/></r>',
    b'<r><a xml:id="i1"/><d xml:id="i2"/></r>',
    b'<r><a xml:id="1x"/></r>',
    b'<r><a xml:id=""/></r>',
    b'<r><a xml:id="a b"/></r>',
    b'<r><a xml:id=" a "/><b xml:id="a"/></r>',
    b'<r><a xml:id="a:b"/></r>',
    b'<r><a xml:id="a&#32;"/><b xml:id="a"/></r>',
    b'<r><a xml:id="&#65;"/><b xml:id="A"/></r>',
    b'<r><a xml:id="i1"/>\n  <d xml:id="i1" q="2"/><e/></r>',
    b'<r><a xml:id="i1"/><d x="1" xml:id="i1" y="2">t</d></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1"/><e xml:id="i1"/><p:q/></r>',
    b'<r><p:q/><a xml:id="i1"/><d xml:id="i1"/></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1"/><b xml:space="z"/></r>',
    b'<!DOCTYPE r [<!ENTITY e "<d xml:id=\'i1\'/>">]><r><a xml:id="i1"/>&e;</r>',
    b"<!DOCTYPE r [<!ENTITY e \"<d xml:id='i1'/>\">]><r>&e;&e;</r>",
    b'<!DOCTYPE r [<!ENTITY e "<d xml:id=\'i1\'/>">]><r>&e;<a xml:id="i1"/></r>',
    b"<!DOCTYPE r [<!ENTITY e \"<d xml:id='i1'/><f xml:id='i1'/>\">]><r>&e;</r>",
    b"<!DOCTYPE r [<!ENTITY e \"<d xml:id='i1'/><f xml:id='i1'/>\">]><r/>",
    b'<!DOCTYPE r [<!ENTITY v "i1">]><r><a xml:id="&v;"/><b xml:id="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id="i1"/><a id="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id="i1"/><b xml:id="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id="1 x"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id ID "d">]><r><a/><a/></r>',
    b'<!DOCTYPE r [<!ATTLIST a xml:id CDATA #IMPLIED>]><r><a xml:id="i1"/><a xml:id="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a xml:id ID "q">]><r><a/><a/></r>',
    b'<r xmlns:x="http://www.w3.org/XML/1998/namespace"><a x:id="i1"/><d xml:id="i1"/></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1"/></r>x',
    b'<r><a xml:id="i1"/><d xml:id="i1"/></r><!--c-->',
    b'<r><a xml:id="\xc3\xa91"/><d xml:id="\xc3\xa91"/></r>',
    b'<r><a xml:id="a\tb"/><d xml:id="a b"/></r>',
    b'<r><a xml:id="a  b"/><d xml:id="a b"/></r>',
    b'<r><a xml:id="i1" xml:id="i1"/></r>',
    b'<r><a id="i1"/><d id="i1"/></r>',
    b'<r><a xml:id="i1"/><d xml:ID="i1"/></r>',
    b'<r><a xml:id="x"/><d xml:id="x"/><e xml:id="y"/><f xml:id="y"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a xml:id="&v;"/><b xml:id="&v;"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a xml:id="&w;"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a xml:id="x&v;"/><b xml:id="x&v;"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><b xml:id="xi1"/><a xml:id="x&v;"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a id="&v;"/><a id="&v;"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a id="&v;"/><a id="i1"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a id=" i1 "/><a id="i1"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a id="i1"/><a id=" i1 "/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a id="a  b"/><a id="a b"/></r>',
    b'<!DOCTYPE r [<!ENTITY v "i1"><!ENTITY w "1 x"><!ATTLIST a id ID #IMPLIED n NMTOKEN #IMPLIED>]><r><a id=""/><a id=""/></r>',
    b'<r><a xml:id=" a "/><b xml:id=" a "/></r>',
    b'<r><a xml:id="a "/><b xml:id="a"/></r>',
    b'<r><a xml:id=" a"/><b xml:id="a"/></r>',
    b'<r><a xml:id=" "/></r>',
    b'<r><a xml:id="  a  "/><b xml:id=" a "/></r>',
    b'<r><a xml:id="a\n"/><b xml:id="a "/></r>',
    b'<r><a xml:id="a&#10;"/><b xml:id="a"/></r>',
    b'<r><a xml:id="a&#10;"/><b xml:id="a&#10;"/></r>',
    b'<r><a xml:id="&amp;"/></r>',
    b'<r><a xml:id="a&amp;"/><b xml:id="a&amp;"/></r>',
    b'<r><a xml:id="a&#38;"/></r>',
    b'<r><a xml:id="&lt;"/></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1"></d></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1" ></d></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1"\n></d></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1"   /></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1" p:x="1"/></r>',
    b'<r><a xml:id="i1"/><p:d xml:id="i1"/></r>',
    b'<r><a xml:id="1"/><d xml:id="i1"/><d xml:id="i1"/></r>',
    b'<r><a xml:id="1x" b="1" b="2"/></r>',
    b'<r><a b="1" xml:id="i1"/><c xml:id="i1" b="1" b="2"/></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1" xmlns:q=""/></r>',
    b'<r><a xml:id="i1"/><d xml:id="i1"/>&u;</r>',
    b"<!DOCTYPE r [<!ATTLIST a xml:id CDATA #IMPLIED>]><r/>",
    b'<!DOCTYPE r [<!ATTLIST a xml:id ID #IMPLIED>]><r><a xml:id="1"/><a xml:id="1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a xml:id NMTOKEN "x">\n]><r><p:q/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><b id="i1"/><b id="i1"/><a id="q"/><b xml:id="q"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED><!ATTLIST a id CDATA #IMPLIED>]><r><a id="i1"/><a id="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED jd ID #IMPLIED>]><r><a id="i1" jd="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST p:a id ID #IMPLIED>]><r xmlns:p="u"><p:a id="i1"/><p:a id="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a p:id ID #IMPLIED>]><r xmlns:p="u"><a p:id="i1"/><a p:id="i1"/></r>',
    b'<!DOCTYPE r [<!ATTLIST a id IDREF #IMPLIED>]><r><a id="i1"/><a id="i1"/></r>',
    b'<!DOCTYPE r [<!ENTITY % p "<!ATTLIST a id ID #IMPLIED>"> %p;]><r><a id="i1"/><a id="i1"/></r>',
    b'<!DOCTYPE r SYSTEM "x" [<!ATTLIST a id ID #IMPLIED>]><r><a id="i1"/><a id="i1"/></r>',
    b'<r><a xml:id="\xc2\xb7"/></r>',
    b'<r><a xml:id="a\xc2\xb7"/><b xml:id="a\xc2\xb7"/></r>',
    b'<r><a xml:id="a.b-c_d"/></r>',
    b'<r><a xml:id="-a"/></r>',
    b"<r><a xml:id='i1'/><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><d xml:id='i1'/></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></r>",
    b"<r><a xml:id='i1'/><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><d xml:id='i1'/></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></r>",
    b"<r><a xml:id='i1'/><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><d xml:id='i1'/></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></r>",
    b"<r><a xml:id='i1'/><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><d xml:id='1x'/></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></r>",
    b"<r><a xml:id='i1'/><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><e><d xml:id='1x'/></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></e></r>",
    b"<!DOCTYPE r [<!ATTLIST a p:id ID #IMPLIED>]><r><a p:id='i1'/><a p:id='i1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID '1 x'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID 'x'>]><r><a id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r xmlns='u'><a id='i1'/><a id='i1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST p:a id ID #IMPLIED>]><r xmlns:p='u' xmlns:q='u'><p:a id='i1'/><q:a id='i1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST p:a id ID #IMPLIED>]><r xmlns:q='u'><p:a id='i1'/><p:a id='i1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='i1'/><a id=' i1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='&#32;i1'/><a id='i1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='i1&#32;'/><a id='i1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='i&#32;&#32;1'/><a id='i 1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='i\t1'/><a id='i 1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='i&#9;1'/><a id='i 1'/></r>",
    b"<r><a xml:id='i&#9;1'/><b xml:id='i\t1'/></r>",
    b"<r><a xml:id='i\r\n1'/><b xml:id='i\n1'/></r>",
    b"<r><a xml:id='i\r1'/><b xml:id='i 1'/></r>",
    b"<?xml:id x?><r/>",
    b"<r><?xml:id x?><a xml:id='x'/></r>",
    b"<!DOCTYPE r [<!ENTITY e 'i1'>]><r><a xml:id='&e;'/><b xml:id='&e;'/></r>",
    b"<!DOCTYPE r [<!ENTITY e '<a xml:id=\"i1\"/>'>]><r>&e;<b xml:id='i1'/>&e;</r>",
    b"<!DOCTYPE r [<!ENTITY e '<a xml:id=\"1x\"/>'>]><r>&e;</r>",
    b"<!DOCTYPE r [<!ENTITY e '<a xml:id=\"i1\"/>'><!ENTITY f '&e;&e;'>]><r>&f;</r>",
    b"<!DOCTYPE r [<!ENTITY e '<a xml:id=\"i1\"/><a xml:id=\"i1\"/>'><!ENTITY f '&e;'>]><r>&f;</r>",
    b"<!DOCTYPE r [<!ENTITY e '&#60;a xml:id=\"i1\"/>'>]><r><b xml:id='i1'/>&e;</r>",
    b"<!DOCTYPE r [<!ENTITY lt2 '&#38;#60;'>]><r><a xml:id='x&lt;'/></r>",
    b"<r><a xml:id='&#x10000;'/></r>",
    b"<r><a xml:id='\xf0\x90\x80\x80'/></r>",
    b"<r><a xml:id='a\xcc\x80'/></r>",
    b"<r><a xml:id='_'/></r>",
    b"<r><a xml:id='a:'/></r>",
    b"<r><a xml:id='\xe2\x80\x8c'/></r>",
    b"<r><a xml:id='a\xe2\x80\x8c'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id=''/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='  '/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='  '/><a id=''/></r>",
    b"<r><a xml:id=''/><b xml:id=''/></r>",
    b"<!DOCTYPE r [<!ATTLIST r id ID #IMPLIED>]><r id='x' xml:id='x'/>",
    b"<!DOCTYPE r [<!ATTLIST r xml:id ID #IMPLIED>]><r xml:id=' x '/>",
    b"<!DOCTYPE r [<!ATTLIST r xml:id ID #IMPLIED>]><r xml:id=' x '><b xml:id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED id2 ID #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED><!ATTLIST a id2 ID #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ELEMENT a ANY><!ATTLIST a id ID #IMPLIED id2 ID #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED id2 ID #IMPLIED><!ELEMENT a ANY>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #FIXED 'x'>]><r><a id='x'/><a id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id ID #IMPLIED xml:id CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id CDATA #IMPLIED xml:id ID #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id NOTATION (x) #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id (x|y) #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id IDREF #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id IDREFS #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id IDREFS #IMPLIED>]><r><a id='x'/><a id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id  ID #IMPLIED>]><r><a id='x'/><a id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id\tID\t#IMPLIED>]><r><a id='x'/><a id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID#IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='x'/><a id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id CDATA #IMPLIED b CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id CDATA #IMPLIED><!ATTLIST a xml:id CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a b ID #IMPLIED c ID #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a b ID #IMPLIED c ID #IMPLIED b CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a b ID #IMPLIED c ID #IMPLIED d CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a b ID #IMPLIED c ID #IMPLIED><!ATTLIST a b CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a b CDATA #IMPLIED b CDATA #IMPLIED>]><r><a xml:id='1'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a b ID #IMPLIED>]><r><a xml:id='x'/><a xml:id='x'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID '1 x'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID ''>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID 'x'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID ' x '>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID '1'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a n NMTOKEN '1 x'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a n IDREF '1'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a n ENTITY '1'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a n NMTOKENS ''>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id ID '1'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a xml:id ID #FIXED '1 x'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID '\xf0\x90\x80\x80'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='\xf0\x90\x80\x80'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a id ID #IMPLIED>]><r><a id='1 x'/></r>",
    b"<r><a xml:id='\xe3\x80\x87'/></r>",
    b"<r><a xml:id='\xe4\xb8\xad'/></r>",
    b"<r><a xml:id='\xc3\x97'/></r>",
    b"<r><a xml:id='a\xcd\xb0'/></r>",
    b"<r><a xml:id='\xcd\xbf'/></r>",
    b"<r><a xml:id='\xe2\x81\xb0'/></r>",
    b"<r><a xml:id='\xef\xbf\xbd'/></r>",
    b"<r><a xml:id='a\xe2\x80\xbf'/></r>",
    b"<!DOCTYPE r [<!ATTLIST b id ID #IMPLIED><!ATTLIST b p:id ID #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST b id ID #IMPLIED><!ATTLIST b jd ID #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST b id ID #IMPLIED>\n<!ATTLIST b jd ID #IMPLIED  >]><r/>",
    b"<!DOCTYPE r [<!ATTLIST b id ID #IMPLIED jd ID #IMPLIED  >]><r/>",
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED><!ATTLIST a n ID #IMPLIED><!ENTITY f "x"><!ENTITY f "x">]><r/>',
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED><!ATTLIST a n ID #IMPLIED><!ENTITY f "x">]><r/>',
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ENTITY f "x"><!ENTITY f "x">]><r/>',
    b'<!DOCTYPE r [<!ENTITY f "x"><!ENTITY f "x">]><r><a xml:id="1"/></r>',
    b"<!DOCTYPE r [<!ATTLIST b p:id ID #IMPLIED><!ATTLIST b id ID #IMPLIED><!ATTLIST b p:id NMTOKEN #IMPLIED>]><r/>",
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ENTITY lt "x">]><r/>',
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ENTITY f "x"><!ENTITY f "y">]><r/>',
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ENTITY % f "x"><!ENTITY % f "y">]><r/>',
    b"<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ATTLIST a n CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ATTLIST a z CDATA #IMPLIED>]><r/>",
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ENTITY f SYSTEM "x"><!ENTITY f SYSTEM "y">]><r/>',
    b"<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!ELEMENT q ANY><!ELEMENT q ANY>]><r/>",
    b'<!DOCTYPE r [<!ATTLIST a jd ID #IMPLIED n ID #IMPLIED><!NOTATION n SYSTEM "a"><!NOTATION n SYSTEM "b">]><r/>',
    b"<!DOCTYPE r [<!ATTLIST a xml:id ID #IMPLIED xml:id CDATA #IMPLIED>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST b p:id ID #IMPLIED id ID #IMPLIED>]><r/>",
    b"<r><a xml:id='\xc4\xb2'/></r>",
    b"<r><a xml:id='\xcd\xb0'/></r>",
    b"<r><a xml:id='\xe2\x80\xbf'/></r>",
    b"<r><a xml:id='a\xe2\x80\xbf'/></r>",
    b"<!DOCTYPE r [<!ATTLIST r p:b CDATA 'x'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST r p:b CDATA 'x'>]><r xmlns:p='u' xmlns:q='u' q:b='1'/>",
    b"<!DOCTYPE r [<!ATTLIST r p:b CDATA 'x'>]><r xmlns:p='u' p:b='1'/>",
    b"<!DOCTYPE r [<!ATTLIST r p:b CDATA #REQUIRED p:b CDATA 'x'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST r p:b CDATA 'x' q:b CDATA 'y'>]><r xmlns:p='u' xmlns:q='u'/>",
    b"<!DOCTYPE r [<!ATTLIST a p:b CDATA 'x'><!ENTITY e '<a/>'>]><r>&e;</r>",
    b"<!DOCTYPE r [<!ATTLIST r xml:lang CDATA 'x' id ID 'x'>]><r><r/></r>",
    b"<r xmlns:p='u' xmlns:q='u'><a p:id='1' q:id='2' q:id='3'/><b xml:space='z'/></r>",
    b"<r xmlns:p='u' xmlns:q='u'><a p:id='1' q:id='2' p:id='3'/><b xml:space='z'/></r>",
    b"<r xmlns:p='u' xmlns:q='u'><a p:id='1' q:id='2'/><b xml:space='z'/></r>",
    b"<!DOCTYPE r [<!ATTLIST a b NMTOKENS '&#9;a'>]><r/>",
    b"<!DOCTYPE r [<!ATTLIST a b (a|b) '&#9;a'>]><r/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA '' q:b CDATA 'x'>]><a/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA ''>]><a q:b='1'/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA ''>]><a q:b='1' b='2'/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA ''>]><a q:b='1' q:b='2'/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA '' xmlns:p CDATA ''>]><a q:b='1' p:b='2'/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA ''>]><a><q:b/></a>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA ''>]><a><c q:b='1'/></a>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA '' q:b CDATA 'x' p:b CDATA 'y' xmlns:p CDATA ''>]><a/>",
    b"<!DOCTYPE a [<!NOTATION n SYSTEM 'x'><!NOTATION n SYSTEM 'y'>]><a/>",
    b"<!DOCTYPE a [<!NOTATION n SYSTEM 'x'>\n<!NOTATION n PUBLIC 'y'  >]><a><b xml:space='z'/></a>",
    b"<!DOCTYPE a [<!NOTATION n SYSTEM 'x'><!NOTATION m SYSTEM 'x'>]><a/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q NMTOKENS ' a  b '>]><a q:c='1'/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns NMTOKENS ' a  b '>]><a/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q NMTOKEN ' u '>]><a xmlns:p='u' p:c='1' q:c='2'/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q CDATA ' u '>]><a/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:q NMTOKENS '&#9;a'>]><a/>",
    b"<a xmlns:q='' q:b='1'/>",
    b"<a xmlns:q='u'><b xmlns:q='' q:c='1'/></a>",
]


@pytest.mark.parametrize("data", CASES, ids=range(len(CASES)))
def test_id_attributes(data):
    assert native_outcome(data) == lxml_outcome(data)


def test_depth_limit_comes_before_the_id_table():
    def deep(n):
        return (
            b"<r><a xml:id='i1'/>"
            + b"<e>" * n
            + b"<d xml:id='i1'/>"
            + b"</e>" * n
            + b"</r>"
        )

    for n in (254, 255, 256):
        assert native_outcome(deep(n)) == lxml_outcome(deep(n)), n
    assert (
        native_outcome(deep(255))
        .error[0]
        .startswith("Excessive depth in document: 256")
    )


def test_duplicate_xml_id_is_rejected():
    data = b'<r><a xml:id="i1"/><d xml:id="i1"/></r>'
    assert native_outcome(data).error == ("ID i1 already defined", 1, 34)


def test_ncname_table_is_current():
    script = str(REPO / "scripts" / "gen_xmlid_names.py")
    run = subprocess.run(
        [sys.executable, script, "--check"], check=False, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr


def test_xml_id_name_characters():
    """Every BMP code point and a sample above it, first and second in an `xml:id`."""
    bad = []
    for cp in [*range(0x80, 0x10000), *range(0x10000, 0x110000, 97)]:
        if 0xD800 <= cp < 0xE000 or cp in (0xFFFE, 0xFFFF):
            continue
        for value in (chr(cp), "a" + chr(cp)):
            data = f"<r><a xml:id='{value}'/></r>".encode()
            if native_outcome(data) != lxml_outcome(data):
                bad.append(value)
    assert not bad, (len(bad), bad[:10])


TYPES = ["ID", "IDREF", "IDREFS", "ENTITY", "ENTITIES", "NMTOKEN", "NMTOKENS", "CDATA"]
TYPES += ["(x|y)", "NOTATION (x|y)"]
DEFAULTS = [
    "1",
    "",
    "1 x",
    "a",
    "a b",
    " a",
    "a ",
    "a:b",
    ":a",
    "-a",
    "a  b",
    "x",
    "\u00e9",
]
DEFAULTS += [
    "a\tb",
    "&#65;",
    "1&#32;x",
    "\u0132",
    "a.b",
    ".a",
    " ",
    "a b ",
    "x  y",
    "a\nb",
]
DEFAULTS += ["&#32;a", "a&#9;b", "\u00b7", "a\u00b7", "a&amp;", "a,b", "&v;", "a&v;"]
DEFAULTS += [
    "&#9;a",
    "&#10;a",
    "&#13;a",
    "&#9;&#9;a",
    "a&#9;",
    "a &#9;b",
    " &#9;a",
    "&#9;",
]


@pytest.mark.parametrize("kind", TYPES)
def test_default_values_fit_the_declared_type(kind):
    bad = []
    for value in DEFAULTS:
        for mode in ("", "#FIXED "):
            for attr in ("b", "xml:id", "p:b"):
                decl = f"<!ATTLIST a {attr} {kind} {mode}'{value}'>"
                data = f"<!DOCTYPE r [<!ENTITY v 'x'>{decl}]><r/>".encode()
                if native_outcome(data) != lxml_outcome(data):
                    bad.append(decl)
    assert not bad, bad[:10]


VALUES = [
    "i1",
    "i2",
    " i1",
    "i1 ",
    "i 1",
    "i\t1",
    "i&#32;1",
    "&#105;1",
    "&v;",
    "x&v;",
    "&w;",
]
VALUES += [
    "",
    " ",
    "1x",
    "a:b",
    "&amp;",
    "i&#10;1",
    "i\n1",
    "&lt;q",
    "\u0132",
    "a\u203f",
]


class Generator:
    """Random documents around ID attributes, attribute declarations and their defaults.

    The default pools keep most documents close to the rules under test.
    `wild=True` widens the pools for the wide-pool tests and discovery runs.
    """

    PIECES: ClassVar[list[str]] = [
        "a",
        "b",
        "1",
        "x",
        " ",
        "  ",
        "\t",
        "\n",
        ":",
        "-",
        ".",
        "_",
        "&#32;",
        "&#9;",
    ]
    PIECES += [
        "&#10;",
        "&#13;",
        "&#x41;",
        "&amp;",
        "&v;",
        "&w;",
        "\u00e9",
        "\u0132",
        "\u00b7",
    ]
    TYPES: ClassVar[list[str]] = [
        "ID",
        "ID",
        "CDATA",
        "NMTOKEN",
        "NMTOKENS",
        "IDREF",
        "IDREFS",
        "ENTITY",
        "ENTITIES",
    ]
    TYPES += ["(x|y)", "(a|b|1)", "NOTATION (n)", "NOTATION (n|m)"]

    def __init__(self, seed, wild=False):
        self.rnd = random.Random(seed)
        self.wild = wild
        self.elems = ["a", "b", "p:a", "q:a"] + (
            ["\u00e9", "s:b", "xml:a"] if wild else []
        )
        self.attrs = [
            "xml:id",
            "id",
            "jd",
            "p:id",
            "q:id",
            "n",
            "xml:space",
            "xml:lang",
        ]
        if wild:
            self.attrs += ["s:id", "\u0133", "xml:base", "p:n", "q:n"]

    def pick(self, items):
        return self.rnd.choice(items)

    def text(self, limit=4):
        return "".join(
            self.pick(self.PIECES) for _ in range(self.rnd.randint(0, limit))
        )

    def attr(self):
        name = self.pick(self.attrs)
        if name == "xml:space":
            value = self.pick(["preserve", "z"])
        elif self.rnd.random() < 0.7:
            value = self.pick(VALUES)
        else:
            value = self.text()
        return f'{name}="{value}"'

    def bindings(self):
        if self.rnd.random() > 0.25:
            return []
        uris = ["u", "u", "v", ""] if self.wild else ["u", "u", "v"]
        prefixes = self.rnd.sample(["p", "q", "s"], self.rnd.randint(1, 2))
        return [f"xmlns:{pfx}='{self.pick(uris)}'" for pfx in prefixes]

    def elem(self, depth):
        rnd = self.rnd
        name = self.pick(self.elems)
        parts = self.bindings() + [self.attr() for _ in range(rnd.randint(0, 3))]
        rnd.shuffle(parts)
        attrs = " ".join(parts)
        kids = ""
        if depth < 4:
            kids = "".join(self.node(depth + 1) for _ in range(rnd.randint(0, 3)))
        blank = self.pick(["", " ", "\n"])
        if not kids and rnd.random() < 0.5:
            return f"<{name} {attrs}{blank}/>"
        return f"<{name} {attrs}{blank}>{kids}</{name}>"

    def node(self, depth):
        r = self.rnd.random()
        if r < 0.15:
            return self.pick(["&e;", "&f;", "&u;"])
        if r < 0.2:
            return self.pick(["<?xml:id x?>", "<!--c-->", "t", " "])
        return self.elem(depth)

    def default(self):
        r = self.rnd.random()
        if r < 0.25:
            return self.pick(["#IMPLIED", "#REQUIRED"])
        fixed = self.pick(["", "", "#FIXED "])
        if r < 0.55:
            value = self.pick(
                ["x", "1", "", "x y", " a ", "&v;", "n", "u", "&#9;a", "a&#32;b"]
            )
        else:
            value = self.text()
        quote = self.pick("'\"")
        return f"{fixed}{quote}{value}{quote}"

    def attlist(self):
        rnd = self.rnd
        defs = []
        for _ in range(self.pick([1, 1, 2, 3])):
            r = rnd.random()
            if r < 0.12:
                name = "xmlns:" + self.pick(["p", "q", "s"])
            elif r < 0.15:
                name = "xmlns"
            else:
                name = self.pick(
                    ["id", "jd", "p:id", "q:id", "n", "xml:id", "xml:lang"]
                )
            defs.append(f"{name} {self.pick(self.TYPES)} {self.default()}")
        decl = f"<!ATTLIST {self.pick(self.elems)} {' '.join(defs)}>"
        if rnd.random() < 0.12 and "'" not in decl and "%" not in decl:
            name = self.pick(["pa", "pb"])
            return f"<!ENTITY % {name} '{decl}'>%{name};"
        return decl

    def dtd(self):
        rnd = self.rnd
        decls = []
        for _ in range(rnd.randint(0, 5)):
            r = rnd.random()
            if r < 0.55:
                decls.append(self.attlist())
            elif r < 0.67:
                decls.append("<!ENTITY e '" + self.elem(3).replace("'", '"') + "'>")
            elif r < 0.75:
                decls.append(self.pick(["<!ENTITY f '&e;&e;'>", "<!ENTITY f 'x'>"]))
            elif r < 0.85:
                decls.append(
                    self.pick(
                        ["<!ENTITY v 'i1'>", "<!ENTITY w '1 x'>", "<!ENTITY lt 'x'>"]
                    )
                )
            elif r < 0.93:
                name = self.pick(["n", "n", "m"])
                ident = self.pick(["SYSTEM 'x'", "PUBLIC 'y'", "PUBLIC 'y' 'x'"])
                decls.append(f"<!NOTATION {name} {ident}>")
            else:
                more = [
                    "<!ENTITY % q 'x'>",
                    "<!ELEMENT a ANY>",
                    "<?p x?>",
                    "<!ELEMENT a EMPTY>",
                ]
                decls.append(
                    self.pick([*more, "<!ENTITY g SYSTEM 'x' NDATA n>", "<!--c-->"])
                )
        if not decls:
            return ""
        return f"<!DOCTYPE {self.pick(['r', 'r', 'a'])} [{''.join(decls)}]>"

    def document(self):
        ns = self.pick(["", " xmlns:p='u'", " xmlns:p='u' xmlns:q='u'", " xmlns:q='v'"])
        body = "".join(self.node(1) for _ in range(self.rnd.randint(1, 4)))
        return (self.dtd() + f"<r{ns}>{body}</r>").encode()


def differences(gen, count=None, seconds=None):
    """Documents on which the native parser and lxml disagree, with how many were compared."""
    bad = []
    done = 0
    deadline = None if seconds is None else time.monotonic() + seconds
    while (count is None or done < count) and (
        deadline is None or time.monotonic() < deadline
    ):
        data = gen.document()
        done += 1
        theirs, ours = lxml_outcome(data), native_outcome(data)
        if ours != theirs:
            bad.append((data, theirs.error, ours.error))
    return done, bad


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_generated_documents(seed):
    count = int(os.environ.get("RUSTY_PPTX_ID_DOCS", "20000"))
    done, bad = differences(Generator(seed), count=count)
    assert not bad, (len(bad), done, bad[:5])


@pytest.mark.parametrize("seed", [11, 12])
def test_generated_documents_from_the_wide_pools(seed):
    """The pools of the discovery runs: prefixes bound to "", non-ASCII names, more prefixes."""
    count = int(os.environ.get("RUSTY_PPTX_ID_DOCS", "20000")) // 2
    done, bad = differences(Generator(seed, wild=True), count=count)
    assert not bad, (len(bad), done, bad[:5])


def discover(seed, seconds):
    """A time-boxed run of the wide grammar: `python tests/xml/test_ids.py SEED SECONDS`."""
    done, bad = differences(Generator(seed, wild=True), seconds=seconds)
    kinds = {}
    for data, theirs, ours in bad:
        verdict = "verdict" if (theirs is None) != (ours is None) else "detail"
        key = (
            verdict,
            (theirs or ("accepted",))[0][:48],
            (ours or ("accepted",))[0][:48],
        )
        kinds.setdefault(key, []).append(data)
    print(f"seed {seed}: {done} documents, {len(bad)} differ, {len(kinds)} classes")
    for key, docs in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
        print(len(docs), key, "\n   ", min(docs, key=len)[:300])


if __name__ == "__main__":
    discover(int(sys.argv[1]), float(sys.argv[2]))
