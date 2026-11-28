<%*
const floors = ["Disgust","Shame","Embarrassment","Guilt","Apathy","Resignation","Confusion","Loneliness","Boredom","Grief","Disappointment","Hurt","Fear","Frustration","Desire","Anger","Contempt","Pride","Courage","Hope","Neutrality","Willingness","Acceptance","Reason","Trust","Compassion","Humility","Belonging","Love","Gratitude","Excitement","Wonder","Joy","Peace"];
// Pick once, then derive the tier from the pick. tp.frontmatter is still empty
// while a new note is being made, so it cannot be read back here.
const floor = (await tp.system.suggester(floors, floors)) ?? "";
const n = floors.indexOf(floor) + 1;
const tier = n === 0 ? "" : (n <= 18 ? "Low" : (n <= 24 ? "Middle" : "High"));
-%>
---
creationDate: <% tp.date.now("YYYY-MM-DDTHH:mm") %>
type: journal
floor: <% floor %>
floor_level: <% tier %>
---



---
*Floor: [[<% floor %>]] · [[<% tier %> Floors]]*

## Concepts
