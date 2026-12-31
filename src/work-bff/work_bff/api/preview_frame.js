// The page of the HTML preview (docs/adr/0002-html-preview.md). It runs in a frame without an
// origin and shows a page a model wrote: no script of that page runs, and nothing in it can
// reach the network. The policy of this document (preview.py) does the blocking; what a policy
// does not govern is taken out here.
"use strict";

(function () {
  // Elements that run, load or point elsewhere. `link` carries preconnect and dns-prefetch,
  // which no policy governs; `meta[http-equiv]` a refresh.
  var REMOVED =
    "script,link,base,meta[http-equiv],iframe,frame,frameset,object,embed,applet,portal,fencedframe,template";
  var ADDRESSES = ["ping", "action", "formaction", "target"];
  // Some browsers make a link of any element of MathML that carries an address.
  var MATHML = "http://www.w3.org/1998/Math/MathML";

  function clean(page) {
    page.querySelectorAll(REMOVED).forEach(function (element) {
      element.remove();
    });
    page.querySelectorAll("*").forEach(function (element) {
      // An animation of SVG that would set the address of a link later.
      var animated = element.getAttribute("attributeName");
      if (animated && /(^|:)href$/i.test(animated.trim())) {
        element.remove();
        return;
      }
      Array.from(element.attributes).forEach(function (attribute) {
        var name = attribute.localName.toLowerCase();
        // A link leads nowhere but to a place on the page itself.
        var linking = element.namespaceURI === MATHML || /^(a|area)$/i.test(element.localName);
        var link = name === "href" && linking && attribute.value.charAt(0) !== "#";
        if (link || name.indexOf("on") === 0 || ADDRESSES.indexOf(name) >= 0) {
          element.removeAttributeNode(attribute);
        }
      });
    });
  }

  var shown = false;
  addEventListener("message", function (event) {
    var data = event.data;
    // Once, and from the page that holds the frame.
    if (shown || event.source !== parent || !data || typeof data.html !== "string") return;
    shown = true;
    // A document of its own: parsing it loads and runs nothing. Its nodes are moved, not
    // written out and parsed again, so what was cleaned is what is shown.
    var page = new DOMParser().parseFromString(data.html, "text/html");
    clean(page);
    document.replaceChild(document.adoptNode(page.documentElement), document.documentElement);
  });
  parent.postMessage({ type: "papaia-preview-ready" }, "*");
})();
